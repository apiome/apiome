// @vitest-environment jsdom
/**
 * The parts of a cached page that depend on the visitor (RCB-30, #7609): the page arrives the same for
 * everybody, and the browser fills in the signed-in reader, the tab and the find box.
 */

import { act, type ReactElement } from 'react';
import { createRoot, hydrateRoot, type Root } from 'react-dom/client';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { segments, linkProps, notFound, query } = vi.hoisted(() => ({
  segments: { current: [] as string[] },
  linkProps: [] as { href: unknown; prefetch: unknown }[],
  notFound: vi.fn(() => {
    throw new Error('NEXT_NOT_FOUND');
  }),
  query: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
  useSelectedLayoutSegments: () => segments.current,
  notFound,
}));
vi.mock('next/link', () => ({
  default: ({ prefetch, href, children, ...rest }: React.ComponentProps<'a'> & { prefetch?: unknown }) => {
    linkProps.push({ href, prefetch });
    return (
      <a href={String(href)} {...rest}>
        {children}
      </a>
    );
  },
}));
vi.mock('../../../lib/db/db', () => ({ default: { query }, isStatementTimeout: () => false }));
vi.mock('../components/SpecViewer', () => ({ SpecViewer: () => <div data-testid="spec-viewer" /> }));

import GlobalError from '../global-error';
import NotFound from '../not-found';
import { IntentLink } from '../components/IntentLink';
import { Navbar } from '../components/Navbar';
import { PageSkeleton } from '../components/PageSkeleton';
import { ReaderProvider } from '../components/ReaderProvider';
import { ReaderStatus } from '../components/ReaderStatus';
import { RequestAccess } from '../components/RequestAccess';
import { ThemeProvider } from '../components/ThemeProvider';
import { RequirePublicProject } from '../tenant/[tenantSlug]/[projectSlug]/RequirePublicProject';
import { VersionClient } from '../tenant/[tenantSlug]/[projectSlug]/[versionSlug]/VersionClient';
import { parseVersionUrl } from '../tenant/[tenantSlug]/[projectSlug]/[versionSlug]/versionUrl';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root | undefined;
/** The address `/api/portal/reader` answers with, or null for nobody. */
let reader: string | null;
let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  reader = null;
  linkProps.length = 0;
  fetchMock = vi.fn(async (url: string) =>
    String(url).startsWith('/api/portal/reader')
      ? Response.json({ email: reader })
      : new Response(null, { status: 404 })
  );
  vi.stubGlobal('fetch', fetchMock);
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
  window.history.replaceState(null, '', '/');
  Reflect.deleteProperty(window, 'matchMedia');
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const byTestId = (id: string) => container.querySelector(`[data-testid="${id}"]`);
const readerCalls = () => fetchMock.mock.calls.filter(([url]) => String(url).startsWith('/api/portal/reader'));

/** Render in the browser and let effects and fetches settle. */
async function mount(element: ReactElement): Promise<void> {
  await act(async () => {
    root = createRoot(container);
    root.render(element);
  });
}

/** Hydrate the server's HTML, as a visitor's browser does with a cached page. */
async function hydrate(element: ReactElement): Promise<{ html: string; errors: unknown[] }> {
  const html = renderToString(element);
  container.innerHTML = html;
  const errors: unknown[] = [];
  await act(async () => {
    root = hydrateRoot(container, element, { onRecoverableError: (error) => errors.push(error) });
  });
  return { html, errors };
}

describe('the signed-in reader', () => {
  const page = (
    <ReaderProvider tenantSlug="acme">
      <ReaderStatus tenantSlug="acme" returnTo="/tenant/acme" />
      <RequestAccess tenantSlug="acme" returnTo="/x" planSlug="gold" planName="Gold" />
      <RequestAccess tenantSlug="acme" returnTo="/x" planSlug="free" planName="Free" />
    </ReaderProvider>
  );

  it('is never in the page itself, and appears once the browser has asked', async () => {
    reader = 'ada@example.com';
    const { html, errors } = await hydrate(page);
    expect(html).not.toContain('ada@example.com');
    expect(html).toContain('reader-sign-in-link');
    expect(errors).toEqual([]);
    expect(byTestId('reader-chip')?.textContent).toContain('ada@example.com');
    expect(container.querySelectorAll('[data-testid="plan-request-access"]')).toHaveLength(2);
    expect(byTestId('plan-sign-in-to-request')).toBeNull();
  });

  it('is asked for once, however many parts show it', async () => {
    await mount(page);
    expect(readerCalls().map(([url]) => url)).toEqual(['/api/portal/reader?tenant=acme']);
  });

  it('stays signed out when nobody is signed in or Browse cannot say', async () => {
    fetchMock.mockRejectedValue(new Error('offline'));
    await mount(page);
    expect(byTestId('reader-sign-in-link')).not.toBeNull();
    expect(container.querySelectorAll('[data-testid="plan-sign-in-to-request"]')).toHaveLength(2);
  });
});

describe('the version page', () => {
  const page = (
    <VersionClient
      version={{ id: 'v', version_id: '2.0.0' }}
      versions={[]}
      changelog={null}
      tenantSlug="acme"
      projectSlug="payments"
      versionSlug="2.0.0"
      restApiBaseUrl="http://localhost:8000/v1"
      mockBaseUrl={null}
      tryItAccess={{ relayToken: null, customHosts: false }}
      reportHref={null}
    />
  );

  it.each([
    ['', 'specification', ''],
    ['?tab=changes', 'changes', ''],
    ['?tab=feedback&find=pet', 'feedback', 'pet'],
    ['?tab=admin', 'specification', ''],
  ])('reads %j as the %s tab', (search, tab, find) => {
    expect(parseVersionUrl(search)).toEqual({ tab, find });
  });

  it('opens the tab its URL names after hydrating the page every visitor gets', async () => {
    window.history.replaceState(null, '', '/tenant/acme/payments/2.0.0?tab=changes');
    const { html, errors } = await hydrate(page);
    expect(html).toContain('spec-viewer');
    expect(errors).toEqual([]);
    expect(container.textContent).toContain('Changelog not available yet.');
    expect(readerCalls()).toHaveLength(0);
  });

  it('fills the find box from the URL and keeps the parameter', async () => {
    window.history.replaceState(null, '', '/tenant/acme/payments/2.0.0?find=pet');
    await hydrate(page);
    expect([...container.querySelectorAll('input')].map((input) => input.value)).toContain('pet');
    expect(window.location.search).toBe('?find=pet');
  });

  it('asks for the reader when the Feedback tab is open', async () => {
    window.history.replaceState(null, '', '/tenant/acme/payments/2.0.0?tab=feedback');
    await hydrate(page);
    expect(readerCalls()).toHaveLength(1);
    expect(byTestId('feedback-signed-out')).not.toBeNull();
  });
});

describe('the navigation bar', () => {
  it.each([
    [['shared', 'home', 'versions'], 'Discover'],
    [['shared', 'mcp', '1'], 'MCP Library'],
    [['mcp', 'acme', 'docs'], 'MCP Library'],
    [['search'], 'Search'],
    [['tenant', 'acme'], undefined],
  ])('for %j marks %s', async (current, label) => {
    segments.current = current;
    await mount(
      <ThemeProvider>
        <Navbar stats={{ tenant_count: 1, project_count: 1, version_count: 1 }} />
      </ThemeProvider>
    );
    const active = [...container.querySelectorAll('nav a')].filter((a) => a.className.includes('bg-[var(--brand-soft)]'));
    expect(active.map((a) => a.textContent)).toEqual(label ? [label] : []);
  });

  it.each([
    ['shows the directory totals', { tenant_count: 1, project_count: 1, version_count: 1 }, 2],
    ['leaves the totals out when they could not be read, and never says 0', null, 0],
  ])('%s', async (_name, stats, strips) => {
    await mount(
      <ThemeProvider>
        <Navbar stats={stats} />
      </ThemeProvider>
    );
    expect(container.querySelectorAll('[aria-label="Directory totals"]')).toHaveLength(strips);
  });
});

describe('IntentLink', () => {
  it('prefetches only once the visitor points at it', async () => {
    const onMouseEnter = vi.fn();
    await mount(<IntentLink href="/tenant/acme" onMouseEnter={onMouseEnter}>Acme</IntentLink>);
    expect(linkProps.at(-1)?.prefetch).toBe(false);
    // React listens to mouseover for onMouseEnter.
    await act(async () => {
      container.querySelector('a')?.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    });
    expect(linkProps.at(-1)?.prefetch).toBeNull();
    expect(onMouseEnter).toHaveBeenCalledTimes(1);
  });

  it('prefetches on keyboard focus', async () => {
    await mount(<IntentLink href="/tenant/acme">Acme</IntentLink>);
    await act(async () => container.querySelector('a')?.focus());
    expect(linkProps.at(-1)?.prefetch).toBeNull();
  });
});

describe('loading, not-found and error pages', () => {
  it('the skeleton says it is loading', async () => {
    await mount(<PageSkeleton />);
    expect(container.querySelector('[role="status"]')?.textContent).toBe('Loading…');
  });

  it('the not-found page leads back to the library and to search', async () => {
    await mount(<NotFound />);
    expect(container.querySelector('h1')?.textContent).toBe('There is nothing public at this address.');
    expect([...container.querySelectorAll('a')].map((a) => a.getAttribute('href'))).toEqual(['/', '/search']);
  });

  it('the global error page is a whole document that offers another try', () => {
    const html = renderToString(<GlobalError error={new Error('boom')} reset={() => undefined} />);
    expect(html).toMatch(/^<html lang="en">/);
    expect(html).toContain('Try again');
    expect(html).not.toContain('boom');
  });
});

describe('RequirePublicProject', () => {
  const props = { params: Promise.resolve({ tenantSlug: 'acme', projectSlug: 'payments' }), children: 'page' };

  it('renders the page of a public project', async () => {
    query.mockResolvedValue({ rows: [{ id: 'p' }] });
    expect(await RequirePublicProject(props)).toBe('page');
  });

  it('answers not found before the skeleton is sent', async () => {
    query.mockResolvedValue({ rows: [] });
    await expect(RequirePublicProject(props)).rejects.toThrow('NEXT_NOT_FOUND');
  });
});
