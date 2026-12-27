// @vitest-environment jsdom
/**
 * Hydration regression tests (RCB-14, #7593).
 *
 * Each test renders a component to HTML the way the server does (en-US, UTC, at one instant, no
 * localStorage), then hydrates that HTML the way a visitor's browser does (de-DE, a far timezone,
 * a couple of minutes later, with stored preferences). React reports any difference between the two
 * renders through `onRecoverableError`; every test expects none.
 */
import { act, type ReactElement } from 'react';
import { renderToString } from 'react-dom/server';
import { hydrateRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DirectoryStatPills } from '../components/DirectoryStatPills';
import { FactsLine } from '../components/FactsLine';
import { NowProvider, useNow } from '../components/NowProvider';
import { ThemeProvider, useTheme } from '../components/ThemeProvider';
import { VersionTimeline } from '../components/VersionTimeline';
import { McpBadgeSnippet } from '../mcp/[tenantSlug]/[endpointSlug]/McpBadgeSnippet';
import { TenantClient } from '../tenant/[tenantSlug]/TenantClient';
import { formatDate } from '../../../lib/format';

// The table view's DataTable navigates with the app router, which only Next.js mounts.
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** The server's render instant. */
const SERVER_NOW = Date.parse('2026-12-05T23:40:00Z');
/** The browser hydrates two minutes later. */
const CLIENT_NOW = SERVER_NOW + 2 * 60_000;
const MINUTE = 60_000;

type LocaleMethod = 'toLocaleString' | 'toLocaleDateString' | 'toLocaleTimeString';

/**
 * Make un-pinned `toLocale*String()` calls behave as in an environment with this default locale
 * and timezone (Node's own default cannot be changed at runtime).
 *
 * @param locale - The default locale to emulate.
 * @param timeZone - The default timezone to emulate.
 * @returns A function that restores the real methods.
 */
function emulateEnvironment(locale: string, timeZone: string): () => void {
  const restores: Array<() => void> = [];
  const patch = (proto: object, method: LocaleMethod, withZone: boolean) => {
    const target = proto as Record<LocaleMethod, (...args: unknown[]) => string>;
    const original = target[method];
    target[method] = function (this: unknown, ...args: unknown[]) {
      const [loc, opts] = args as [unknown, Intl.DateTimeFormatOptions | undefined];
      const options = withZone ? { timeZone, ...(opts ?? {}) } : opts;
      return original.call(this, loc ?? locale, options);
    };
    restores.push(() => {
      target[method] = original;
    });
  };
  patch(Number.prototype, 'toLocaleString', false);
  patch(Date.prototype, 'toLocaleString', true);
  patch(Date.prototype, 'toLocaleDateString', true);
  patch(Date.prototype, 'toLocaleTimeString', true);
  return () => restores.forEach((restore) => restore());
}

let container: HTMLDivElement;
let root: Root | undefined;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  window.localStorage.clear();
  container = document.createElement('div');
  document.body.appendChild(container);
});

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  container.remove();
  window.localStorage.clear();
  vi.useRealTimers();
  vi.restoreAllMocks();
  Reflect.deleteProperty(window, 'matchMedia');
});

/**
 * Server-render `element`, then hydrate it as a de-DE visitor in Auckland two minutes later.
 *
 * @param element - The tree to render (the same tree on both sides, as Next.js does).
 * @param storage - localStorage entries the visitor has (invisible to the server render).
 * @returns The errors React reported while hydrating.
 */
async function serverThenHydrate(
  element: ReactElement,
  storage: Record<string, string> = {}
): Promise<unknown[]> {
  vi.setSystemTime(SERVER_NOW);
  const restoreServer = emulateEnvironment('en-US', 'UTC');
  // The server has no window: hide jsdom's while rendering the HTML.
  vi.stubGlobal('window', undefined);
  let html: string;
  try {
    html = renderToString(element);
  } finally {
    vi.unstubAllGlobals();
    restoreServer();
  }
  container.innerHTML = html;

  vi.setSystemTime(CLIENT_NOW);
  for (const [key, value] of Object.entries(storage)) window.localStorage.setItem(key, value);
  const errors: unknown[] = [];
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  const restoreClient = emulateEnvironment('de-DE', 'Pacific/Auckland');
  try {
    await act(async () => {
      root = hydrateRoot(container, element, { onRecoverableError: (error) => errors.push(error) });
    });
  } finally {
    restoreClient();
  }
  return errors;
}

/** Wrap a tree as the root layout does. */
function withNow(children: ReactElement): ReactElement {
  return <NowProvider now={SERVER_NOW}>{children}</NowProvider>;
}

describe('hydration (#7593)', () => {
  it('navbar totals print the same grouping on the server and in a de-DE browser', async () => {
    const errors = await serverThenHydrate(
      <DirectoryStatPills stats={{ tenant_count: 1234, project_count: 5678, version_count: 91011 }} />
    );
    expect(errors).toEqual([]);
    expect(container.textContent).toContain('1,234');
  });

  it('a relative time on a rounding boundary uses the server render time while hydrating', async () => {
    const element = withNow(
      <FactsLine
        facts={{
          operation_count: 2,
          schema_count: null,
          quality_grade: null,
          quality_score: null,
          mock_enabled: false,
          sdk_available: false,
          facts_format: null,
          facts_published_at: new Date(SERVER_NOW - 59 * MINUTE).toISOString(),
        }}
      />
    );
    const errors = await serverThenHydrate(element);
    expect(errors).toEqual([]);
  });

  it('the version timeline agrees on dates near midnight UTC and on relative times', async () => {
    const publishedAt = new Date(SERVER_NOW - 59 * MINUTE).toISOString();
    const errors = await serverThenHydrate(
      withNow(
        <VersionTimeline
          tenantSlug="acme"
          projectSlug="pets"
          versions={[
            { id: '1', version_id: '1.0.0', published: true, published_at: publishedAt },
          ]}
        />
      )
    );
    expect(errors).toEqual([]);
    expect(container.textContent).toContain(formatDate(publishedAt) as string);
  });

  it('a stored table layout arrives after hydration instead of mismatching the server grid', async () => {
    const errors = await serverThenHydrate(
      <TenantClient
        tenantSlug="acme"
        restApiBaseUrl="https://api.example.com/v1"
        tenant={{ id: 't', name: 'Acme', slug: 'acme', created_at: '2026-12-05T23:30:00Z' }}
        projects={[
          { id: 'p', name: 'Pets', slug: 'pets', created_at: '2026-12-05T23:30:00Z', operation_count: 1234 },
        ]}
      />,
      { 'apiome-browse:tenant-layout': 'table' }
    );
    expect(errors).toEqual([]);
    // The stored preference still wins once the page is live.
    expect(container.querySelector('table')).not.toBeNull();
  });

  it('stored themes arrive after hydration', async () => {
    function Probe() {
      const { theme, specTheme } = useTheme();
      return (
        <span>
          {theme}/{specTheme}
        </span>
      );
    }
    // jsdom has no matchMedia, so there is nothing to spy on: define it (afterEach removes it).
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      value: (query: string) => ({
        matches: false,
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      }),
    });
    const errors = await serverThenHydrate(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
      { theme: 'dark', specTheme: 'nord' }
    );
    expect(errors).toEqual([]);
    expect(container.textContent).toBe('dark/nord');
  });

  it('the badge snippet shows the page origin once hydrated, as Copy copies it', async () => {
    const errors = await serverThenHydrate(
      <McpBadgeSnippet
        restApiBaseUrl="https://api.example.com"
        tenantSlug="t"
        endpointSlug="e"
        endpointName="Endpoint"
      />
    );
    expect(errors).toEqual([]);
    expect(container.querySelector('code')?.textContent).toContain(
      `${window.location.origin}/mcp/t/e`
    );
  });

  it('useNow returns the server render time while hydrating, then the browser clock', async () => {
    const seen: number[] = [];
    function Probe() {
      const now = useNow();
      seen.push(now);
      return <span>{now}</span>;
    }
    const errors = await serverThenHydrate(withNow(<Probe />));
    expect(errors).toEqual([]);
    expect(seen[0]).toBe(SERVER_NOW);
    expect(container.textContent).toBe(String(CLIENT_NOW));
  });
});
