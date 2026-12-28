// @vitest-environment jsdom
/**
 * Overlapping specification loads (RCB-19, #7598): when an earlier request answers after a later one,
 * the spec viewer and the compare page keep what the visitor chose last.
 */

import { act, type ReactElement } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { router } = vi.hoisted(() => ({
  router: { push: () => undefined, replace: () => undefined, prefetch: () => undefined },
}));
// One router for every render, as in Next: a new one would start the compare page's load again.
vi.mock('next/navigation', () => ({ useRouter: () => router }));

import { SpecViewer } from '../components/SpecViewer';
import { ThemeProvider } from '../components/ThemeProvider';
import { CompareClient } from '../tenant/[tenantSlug]/[projectSlug]/compare/CompareClient';
import { VersionClient } from '../tenant/[tenantSlug]/[projectSlug]/[versionSlug]/VersionClient';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const REST = 'https://api.example.com/v1';

interface PendingRequest {
  url: string;
  signal: AbortSignal | undefined;
  resolve: (response: Response) => void;
  reject: (reason: unknown) => void;
}

let container: HTMLDivElement;
let root: Root;
let requests: PendingRequest[];

beforeEach(() => {
  requests = [];
  // A request ends only when the test answers it. Aborting does not end it, so a late answer still
  // arrives, as it does when the abort comes after the body was read.
  vi.stubGlobal(
    'fetch',
    (url: string, init?: RequestInit) =>
      new Promise<Response>((resolve, reject) => {
        requests.push({ url, signal: init?.signal ?? undefined, resolve, reject });
      })
  );
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    value: () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }),
  });
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  Reflect.deleteProperty(window, 'matchMedia');
  vi.unstubAllGlobals();
});

const render = (element: ReactElement) => act(async () => root.render(<ThemeProvider>{element}</ThemeProvider>));

/** The only request sent to an address ending in `path`. */
function request(path: string): PendingRequest {
  const found = requests.filter((r) => r.url === `${REST}/${path}`);
  expect(found).toHaveLength(1);
  return found[0];
}

const answer = (path: string, body: unknown) => act(async () => request(path).resolve(Response.json(body)));
const fail = (path: string, reason: unknown) => act(async () => request(path).reject(reason));

const clickButton = (label: string) =>
  act(async () => {
    const button = [...container.querySelectorAll('button')].find((b) => b.textContent === label);
    if (!button) throw new Error(`no button ${label}`);
    button.click();
  });

const text = () => container.textContent ?? '';

describe('the spec viewer', () => {
  const OPENAPI = { openapi: '3.1.0', info: { title: 'Payments document', version: '2.0.0' }, paths: {} };
  const ARAZZO = { arazzo: '1.0.0', workflows: [{ workflowId: 'refund-order' }] };
  const onSpecChange = vi.fn();

  beforeEach(async () => {
    onSpecChange.mockReset();
    await render(
      <SpecViewer
        tenantSlug="acme"
        projectSlug="payments"
        versionSlug="2.0.0"
        restApiBaseUrl={REST}
        onSpecChange={onSpecChange}
      />
    );
    await clickButton('Arazzo');
  });

  it('ignores an earlier format that answers last', async () => {
    await answer('arazzo/acme/payments/2.0.0', ARAZZO);
    await answer('schema/acme/payments/2.0.0', OPENAPI);
    expect(text()).toContain('refund-order');
    expect(onSpecChange.mock.calls).toEqual([[ARAZZO, 'arazzo']]);
  });

  it('keeps loading when the earlier format answers first', async () => {
    await answer('schema/acme/payments/2.0.0', OPENAPI);
    expect(text()).toContain('Loading specification');
    expect(onSpecChange).not.toHaveBeenCalled();
    await answer('arazzo/acme/payments/2.0.0', ARAZZO);
    expect(text()).toContain('refund-order');
    expect(text()).not.toContain('Loading specification');
  });

  it('ignores an earlier format that fails last', async () => {
    await answer('arazzo/acme/payments/2.0.0', ARAZZO);
    await fail('schema/acme/payments/2.0.0', new TypeError('Failed to fetch'));
    expect(text()).toContain('refund-order');
    expect(text()).not.toContain('Could not load specification');
    expect(onSpecChange.mock.calls).toEqual([[ARAZZO, 'arazzo']]);
  });

  it('aborts the earlier request, and only that one', () => {
    expect(request('schema/acme/payments/2.0.0').signal?.aborted).toBe(true);
    expect(request('arazzo/acme/payments/2.0.0').signal?.aborted).toBe(false);
  });
});

describe('a version page that leaves the Specification tab while it loads', () => {
  const OPENAPI = { openapi: '3.1.0', info: { title: 'Payments' }, paths: { '/refunds': { get: { responses: {} } } } };
  const outline = () => container.querySelector('[aria-label="Specification navigation"]')?.textContent;

  const open = (search: string) => {
    window.history.replaceState(null, '', `/tenant/acme/payments/2.0.0${search}`);
    return render(
      <VersionClient
        version={{ id: 'v', version_id: '2.0.0' }}
        versions={[]}
        changelog={null}
        tenantSlug="acme"
        projectSlug="payments"
        versionSlug="2.0.0"
        restApiBaseUrl={REST}
        mockBaseUrl={null}
        tryItAccess={{ relayToken: null, customHosts: false }}
        reportHref={null}
      />
    );
  };

  afterEach(() => window.history.replaceState(null, '', '/'));

  it.each(['feedback', 'changes'])('still gets the outline when opened on ?tab=%s', async (tab) => {
    await open(`?tab=${tab}`);
    await answer('schema/acme/payments/2.0.0', OPENAPI);
    expect(outline()).toContain('/refunds');
  });

  it('still gets the outline when the visitor changes tabs', async () => {
    await open('');
    await clickButton('Feedback');
    await answer('schema/acme/payments/2.0.0', OPENAPI);
    expect(outline()).toContain('/refunds');
  });
});

describe('the compare page', () => {
  const versions = ['3.0.0', '2.0.0', '1.0.0'].map((v) => ({ id: v, version_id: v }));
  const spec = (title: string) => ({ info: { title } });

  /** Choose a version in one of the two selects. */
  const choose = (label: string, version: string) =>
    act(async () => {
      const select = container.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`)!;
      select.value = version;
      select.dispatchEvent(new Event('change', { bubbles: true }));
    });

  /** Answer the n-th pair of requests. */
  const answerPair = (n: number, source: string, target: string) =>
    act(async () => {
      requests[n * 2].resolve(Response.json(spec(source)));
      requests[n * 2 + 1].resolve(Response.json(spec(target)));
    });

  beforeEach(async () => {
    await render(
      <CompareClient
        project={{ id: 'p', name: 'Payments' }}
        versions={versions}
        changelogs={[]}
        tenantSlug="acme"
        projectSlug="payments"
        restApiBaseUrl={REST}
        initialV1="2.0.0"
        initialV2="3.0.0"
      />
    );
    await choose('Source version', '1.0.0');
    expect(requests.map((r) => r.url.split('/').pop())).toEqual(['2.0.0', '3.0.0', '1.0.0', '3.0.0']);
  });

  it('ignores an earlier pair that answers last', async () => {
    await answerPair(1, 'newest-source', 'newest-target');
    await answerPair(0, 'older-source', 'older-target');
    expect(text()).toContain('newest-source');
    expect(text()).not.toContain('older-source');
  });

  it('keeps loading when the earlier pair answers first', async () => {
    await answerPair(0, 'older-source', 'older-target');
    expect(text()).toContain('Loading specifications...');
    await answerPair(1, 'newest-source', 'newest-target');
    expect(text()).toContain('newest-source');
    expect(text()).not.toContain('Loading specifications...');
  });

  it('ignores an earlier pair that fails last', async () => {
    await answerPair(1, 'newest-source', 'newest-target');
    await act(async () => requests[0].reject(new TypeError('Failed to fetch')));
    expect(text()).toContain('newest-source');
    expect(text()).not.toContain('Could not load specifications');
  });

  it('aborts both earlier requests, and only those', () => {
    expect(requests.map((r) => r.signal?.aborted)).toEqual([true, true, false, false]);
  });
});
