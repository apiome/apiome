/**
 * The browser's side of the timings (OPS-1.15, #8188): what `lib/browser-timings/measure.ts` measures and
 * sends, and that `BrowserTimings` sends nothing for a page view that was not chosen.
 */

import React from 'react';
import { act, render } from '@testing-library/react';

import { Interactions, reportPageView } from '../lib/browser-timings/measure';
import { UI_PAGES } from '../lib/browser-timings/routes';

type Entry = Partial<PerformanceEntry> & { interactionId?: number };

/** The browser's entries by type, handed to an observer when it starts (`buffered`) or when it is read. */
let buffered: Record<string, Entry[]>;
let unread: Record<string, Entry[]>;
let asked: PerformanceObserverInit[];
let supported: string[];

class FakeObserver {
  static get supportedEntryTypes(): string[] {
    return supported;
  }
  private type = '';
  constructor(private readonly callback: (list: { getEntries(): Entry[] }) => void) {}
  observe(options: PerformanceObserverInit): void {
    asked.push(options);
    this.type = options.type ?? '';
    const entries = buffered[this.type];
    if (entries) this.callback({ getEntries: () => entries });
  }
  takeRecords(): Entry[] {
    return unread[this.type] ?? [];
  }
  disconnect(): void {}
}

const sent = jest.fn();
let visibility: DocumentVisibilityState;
let navigation: Record<string, unknown>;
let visibilityEntries: Entry[];

/** Hide the page, as switching tabs or leaving it does. */
function hide(): void {
  visibility = 'hidden';
  document.dispatchEvent(new Event('visibilitychange'));
}

beforeEach(() => {
  buffered = {};
  unread = {};
  asked = [];
  supported = ['largest-contentful-paint', 'first-input', 'event'];
  visibility = 'visible';
  navigation = {};
  visibilityEntries = [];
  sent.mockReset().mockResolvedValue({ ok: true });
  Object.assign(globalThis, { PerformanceObserver: FakeObserver, fetch: sent });
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => visibility });
  Object.defineProperty(performance, 'getEntriesByType', {
    configurable: true,
    value: (type: string) =>
      type === 'navigation' ? [navigation] : type === 'visibility-state' ? visibilityEntries : [],
  });
});

const view = { pathname: '/ade/dashboard/projects/4711/consumers', routes: UI_PAGES, url: '/api/browser-timings' };
const body = () => JSON.parse(sent.mock.calls[0][1].body);

describe('reportPageView', () => {
  it('sends the template and the two timings once, when the page is first hidden', () => {
    buffered = {
      'largest-contentful-paint': [{ startTime: 800.2 }, { startTime: 1450.4 }],
      'first-input': [{ entryType: 'first-input', interactionId: 7, duration: 40 }],
    };
    unread = { event: [{ entryType: 'event', interactionId: 9, duration: 112 }] };
    reportPageView(view);
    expect(sent).not.toHaveBeenCalled();
    hide();
    hide();
    expect(sent).toHaveBeenCalledTimes(1);
    expect(body()).toEqual({
      route: '/ade/dashboard/projects/[projectId]/consumers',
      page_load_ms: 1450,
      click_delay_ms: 112,
    });
  });

  it('carries nothing that names a person or a workspace, in the body or beside it', () => {
    window.history.replaceState(null, '', '/ade/dashboard/projects/acme-corp/consumers?email=ada@example.com#token');
    document.cookie = 'better-auth.session_token=secret-of-ada';
    document.title = 'Ada Lovelace, acme-corp';
    buffered = { 'largest-contentful-paint': [{ startTime: 900, name: 'https://cdn/ada.png' }] };
    reportPageView({ ...view, pathname: window.location.pathname });
    hide();
    const [url, init] = sent.mock.calls[0];
    expect(url).toBe('/api/browser-timings');
    // No cookie, and a referrer without the page's address: only the report and what every request has.
    expect(init).toEqual({
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{"route":"/ade/dashboard/projects/[projectId]/consumers","page_load_ms":900}',
      credentials: 'omit',
      referrerPolicy: 'strict-origin',
      keepalive: true,
    });
    expect(JSON.stringify(sent.mock.calls)).not.toMatch(/acme|ada|example|token|secret/i);
  });

  it('sends nothing for an address that is none of the pages', () => {
    buffered = { 'largest-contentful-paint': [{ startTime: 900 }] };
    reportPageView({ ...view, pathname: '/acme-corp/ada' });
    hide();
    expect(asked).toEqual([]);
    expect(sent).not.toHaveBeenCalled();
  });

  it('sends nothing when nothing was measured', () => {
    reportPageView(view);
    hide();
    expect(sent).not.toHaveBeenCalled();
  });

  it('has no page load for a page that was hidden while it loaded', () => {
    buffered = { 'largest-contentful-paint': [{ startTime: 90_000 }], event: [{ interactionId: 1, duration: 24 }] };
    visibilityEntries = [{ name: 'hidden' }, { name: 'visible' }];
    reportPageView(view);
    hide();
    expect(body()).toEqual({ route: expect.any(String), click_delay_ms: 24 });
  });

  it('leaves out a timing the browser does not offer', () => {
    supported = ['largest-contentful-paint'];
    buffered = { 'largest-contentful-paint': [{ startTime: 900 }], event: [{ interactionId: 1, duration: 24 }] };
    reportPageView(view);
    hide();
    expect(asked).toEqual([{ type: 'largest-contentful-paint', buffered: true }]);
    expect(body()).toEqual({ route: expect.any(String), page_load_ms: 900 });
  });

  it('counts from when the visitor saw a page the browser prepared, and a minute at most', () => {
    navigation = { activationStart: 500 };
    buffered = { 'largest-contentful-paint': [{ startTime: 700 }], event: [{ interactionId: 1, duration: 90_000 }] };
    reportPageView(view);
    hide();
    expect(body()).toMatchObject({ page_load_ms: 200, click_delay_ms: 60_000 });
  });
});

describe('Interactions', () => {
  const add = (interactions: Interactions, interactionId: number | undefined, duration: number, entryType = 'event') =>
    interactions.add({ interactionId, duration, entryType } as never);

  it('is the slowest event of the slowest interaction, and leaves out what is no interaction', () => {
    const interactions = new Interactions();
    expect(interactions.delay()).toBeUndefined();
    add(interactions, 0, 900);
    add(interactions, undefined, 900);
    expect(interactions.delay()).toBeUndefined();
    add(interactions, 1, 30);
    add(interactions, 1, 80);
    add(interactions, 2, 50);
    expect(interactions.delay()).toBe(80);
  });

  it('leaves out the slowest 1 in 50 of many', () => {
    const interactions = new Interactions();
    for (let id = 1; id <= 100; id += 1) add(interactions, id, id);
    expect(interactions.delay()).toBe(98);
  });

  it('takes the first click of a browser without interaction ids', () => {
    const interactions = new Interactions();
    add(interactions, undefined, 48, 'first-input');
    expect(interactions.delay()).toBe(48);
  });
});

describe('BrowserTimings', () => {
  /** Load a page that came with a sampling rate, leave it, and return how often it reported. */
  async function visit(rate: number | null, chance: number): Promise<number> {
    jest.resetModules(); // The component decides once for each document: each visit is a new one.
    jest.doMock('react', () => React);
    jest.spyOn(Math, 'random').mockReturnValue(chance);
    window.history.replaceState(null, '', '/login');
    navigation = { serverTiming: rate === null ? [] : [{ name: 'apiome-browser-timings', duration: rate }] };
    buffered = { 'largest-contentful-paint': [{ startTime: 900 }] };
    const { default: BrowserTimings } = await import('../src/app/components/BrowserTimings');
    await act(async () => {
      render(<BrowserTimings />);
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    hide();
    return sent.mock.calls.length;
  }
  afterEach(() => jest.restoreAllMocks());

  it('reports a page view that was chosen', async () => {
    expect(await visit(0.1, 0.05)).toBe(1);
    expect(body()).toEqual({ route: '/login', page_load_ms: 900 });
  });

  it('sends nothing for one that was not', async () => {
    expect(await visit(0.1, 0.1)).toBe(0);
  });

  it('sends nothing, and measures nothing, with the setting at 0', async () => {
    expect(await visit(null, 0)).toBe(0);
    expect(asked).toEqual([]);
  });
});
