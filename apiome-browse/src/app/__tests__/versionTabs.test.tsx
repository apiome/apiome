// @vitest-environment jsdom
/**
 * The version page's tabs share one specification (RCB-17, #7596): it is there whichever tab the page
 * opens on, and changing tabs neither fetches it again nor resets the format and view the visitor chose.
 */

import { act, StrictMode, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));
// The Code and Visual views are loaded on demand; a stand-in is enough to see that one is open.
vi.mock('next/dynamic', () => ({ default: () => () => <div data-testid="lazy-view" /> }));

import { ThemeProvider } from '../components/ThemeProvider';
import { VersionClient } from '../tenant/[tenantSlug]/[projectSlug]/[versionSlug]/VersionClient';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const REST = 'https://api.example.com/v1';
const MOCK = 'https://mock.example.com/acme/payments/2.0.0';
const PAGE = '/tenant/acme/payments/2.0.0';
const OPENAPI = {
  openapi: '3.1.0',
  info: { title: 'Payments', version: '2.0.0' },
  paths: { '/payments': { get: { summary: 'List payments', responses: {} } } },
};
const ARAZZO = { arazzo: '1.0.0', workflows: [{ workflowId: 'refund' }] };

let container: HTMLDivElement;
let root: Root | undefined;
let fetchMock: ReturnType<typeof vi.fn>;
let scrolledTo: string[];

beforeEach(() => {
  fetchMock = vi.fn(async (input: string) => {
    const url = String(input);
    if (url.startsWith('/api/portal/reader')) return Response.json({ email: 'ada@example.com' });
    if (url.startsWith('/api/portal/feedback')) return Response.json({ threads: [] });
    if (url.startsWith(`${REST}/schema/`)) return Response.json(OPENAPI);
    if (url.startsWith(`${REST}/arazzo/`)) return Response.json(ARAZZO);
    return new Response(null, { status: 404 });
  });
  vi.stubGlobal('fetch', fetchMock);
  vi.stubGlobal('requestAnimationFrame', (run: FrameRequestCallback) => {
    run(0);
    return 0;
  });
  scrolledTo = [];
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolledTo.push(this.closest('[hidden]') ? `hidden ${this.id}` : this.id);
  };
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
  Reflect.deleteProperty(Element.prototype, 'scrollIntoView');
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Open the version page at an address and let effects and fetches settle. */
async function open(search: string, wrap: (page: ReactNode) => ReactNode = (page) => page): Promise<void> {
  window.history.replaceState(null, '', `${PAGE}${search}`);
  await act(async () => {
    root = createRoot(container);
    root.render(
      wrap(
        <ThemeProvider>
          <VersionClient
            version={{ id: 'v', version_id: '2.0.0' }}
            versions={[]}
            changelog={null}
            tenantSlug="acme"
            projectSlug="payments"
            versionSlug="2.0.0"
            restApiBaseUrl={REST}
            mockBaseUrl={MOCK}
            tryItAccess={{ relayToken: null, customHosts: false }}
            reportHref={null}
          />
        </ThemeProvider>
      )
    );
  });
}

const click = (element: Element | null | undefined) =>
  act(async () => {
    if (!element) throw new Error('nothing to click');
    element.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
  });
const openTab = (tab: string) => click(container.querySelector(`[data-testid="version-tab-${tab}"]`));
const clickButton = (label: string) =>
  click([...container.querySelectorAll('button')].find((button) => button.textContent === label));

/** How often a specification document was fetched. */
const specCalls = () =>
  fetchMock.mock.calls.map(([url]) => String(url)).filter((url) => /\/v1\/(schema|arazzo|json)\//.test(url));
const outline = () => container.querySelector('[aria-label="Specification navigation"]')?.textContent;
/** The operation's row in the Overview, or null when the row is missing or on a hidden tab. */
const visibleRow = () => {
  const row = container.querySelector('li[id^="op-"]');
  return row && !row.closest('[hidden]') ? row : null;
};

describe('a version page opened on another tab', () => {
  it.each(['feedback', 'changes'])('has the outline and the mock command on ?tab=%s', async (tab) => {
    await open(`?tab=${tab}`);
    expect(outline()).toContain('/payments');
    expect(container.textContent).toContain(`${MOCK}/payments`);
    expect(visibleRow()).toBeNull();
    expect(specCalls()).toHaveLength(1);
  });

  it('offers the operations in the About picker', async () => {
    await open('?tab=feedback');
    const options = [...container.querySelectorAll('#feedback-target option')].map((option) => option.textContent);
    expect(options).toEqual(['Whole API', 'GET /payments']);
  });

  it('shows the specification without fetching it again', async () => {
    await open('?tab=feedback');
    await openTab('specification');
    expect(visibleRow()).not.toBeNull();
    expect(specCalls()).toHaveLength(1);
  });

  it('leaves the "/" shortcut to the catalog search, with no hidden find box to take it', async () => {
    await open('?tab=feedback');
    expect(container.querySelector('[data-find-primary]')).toBeNull();
    await openTab('specification');
    expect(container.querySelector('[data-find-primary]')).not.toBeNull();
  });

  it('scrolls to the linked operation once the Specification tab is shown', async () => {
    await open('');
    const anchor = visibleRow()?.id;
    act(() => root?.unmount());
    scrolledTo = [];

    await open(`?tab=feedback#${anchor}`);
    expect(scrolledTo).toEqual([]);
    await openTab('specification');
    expect(scrolledTo).toEqual([anchor]);
  });

  it('still loads the specification when effects run twice', async () => {
    await open('?tab=feedback', (page) => <StrictMode>{page}</StrictMode>);
    expect(outline()).toContain('/payments');
  });
});

describe('leaving the Specification tab and coming back', () => {
  it.each(['feedback', 'changes'])('keeps the format and the view, and fetches nothing, by way of %s', async (tab) => {
    await open('');
    await clickButton('Arazzo');
    await clickButton('Visual');
    expect(outline()).toContain('refund');
    const before = specCalls();

    await openTab(tab);
    await openTab('specification');
    expect(specCalls()).toEqual(before);
    expect(outline()).toContain('refund');
    expect(container.querySelector('[data-testid="lazy-view"]')).not.toBeNull();
  });
});
