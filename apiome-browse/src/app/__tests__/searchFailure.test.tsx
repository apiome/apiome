// @vitest-environment jsdom
/**
 * What a visitor sees when a search fails (RCB-22, #7601): the search page and the palette say so,
 * and neither claims that nothing matches.
 */
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SearchPalette } from '../components/search/SearchPalette';
import { openSearchPalette } from '../components/search/searchPaletteBus';
import SearchError from '../search/error';

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: () => undefined, prefetch: () => undefined }) }));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const NO_MATCH = 'Nothing in the latest versions matches';
const UNAVAILABLE = 'Suggestions are not available right now.';

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/** Open the palette on a query and wait for its (debounced) suggestions. */
async function suggest(query: string): Promise<string> {
  await act(async () => root.render(<SearchPalette />));
  await act(async () => openSearchPalette(query));
  await act(async () => vi.advanceTimersByTimeAsync(1_000));
  return container.textContent ?? '';
}

describe('the search palette', () => {
  it('says suggestions are unavailable on a 503, and still offers the full search', async () => {
    vi.stubGlobal('fetch', async () => Response.json({ detail: 'x' }, { status: 503 }));
    const text = await suggest('order');
    expect(text).toContain(UNAVAILABLE);
    expect(text).not.toContain(NO_MATCH);
    expect(text).not.toContain('0 name matches');
    expect(text).toContain('Search the API Library for');
  });

  it('says that nothing matches only when the search ran', async () => {
    vi.stubGlobal('fetch', async () =>
      Response.json({ q: 'order', rows: [], total: 0, totalAllKinds: 0, truncated: false, kinds: [], tookMs: 1 })
    );
    const text = await suggest('order');
    expect(text).toContain(NO_MATCH);
    expect(text).not.toContain(UNAVAILABLE);
  });

  it('waits out a 429 with what it shows, then asks again (REL-9, #8097)', async () => {
    const hits = (count: number) =>
      Response.json({ q: 'x', rows: [], total: count, totalAllKinds: count, truncated: false, kinds: [{ value: 'schema', count }], tookMs: 1 });
    const answers = [
      hits(7),
      Response.json({ detail: 'x' }, { status: 429, headers: { 'Retry-After': '5' } }),
      hits(9),
    ];
    const fetchMock = vi.fn(async () => answers.shift()!);
    vi.stubGlobal('fetch', fetchMock);
    expect(await suggest('ord')).toContain('7 name matches');

    const input = container.querySelector('input') as HTMLInputElement;
    const type = async (value: string) => {
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
        input.dispatchEvent(new Event('input', { bubbles: true }));
      });
      await act(async () => vi.advanceTimersByTimeAsync(1_000));
    };
    await type('orde');
    // Typing on while it waits sends nothing either.
    await type('order');
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(container.textContent).toContain('All schemas matching');
    expect(container.textContent).not.toContain(UNAVAILABLE);
    expect(container.textContent).not.toContain(NO_MATCH);

    await act(async () => vi.advanceTimersByTimeAsync(5_000));
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(container.textContent).toContain('9 name matches');
  });

  describe('while a suggestion request is running (RCB-36, #7615)', () => {
    /** The signal of each request sent; a request ends only when it is aborted, as `fetch` does. */
    let signals: AbortSignal[];

    beforeEach(() => {
      signals = [];
      vi.stubGlobal('fetch', (_url: string, init: RequestInit) => {
        const signal = init.signal as AbortSignal;
        signals.push(signal);
        return new Promise((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(signal.reason));
        });
      });
    });

    /** Type into the palette's box and wait past the debounce. */
    async function type(value: string): Promise<void> {
      const input = container.querySelector('input') as HTMLInputElement;
      const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
      await act(async () => {
        setValue.call(input, value);
        input.dispatchEvent(new Event('input', { bubbles: true }));
      });
      await act(async () => vi.advanceTimersByTimeAsync(1_000));
    }

    it('typing on aborts the earlier request, and only that one', async () => {
      await suggest('ord');
      expect(signals.map((s) => s.aborted)).toEqual([false]);
      await type('order');
      expect(signals.map((s) => s.aborted)).toEqual([true, false]);
      expect(container.textContent).not.toContain(UNAVAILABLE);
    });

    it('clearing the box aborts it', async () => {
      await suggest('order');
      await type('');
      expect(signals.map((s) => s.aborted)).toEqual([true]);
    });

    it('closing the palette aborts it', async () => {
      await suggest('order');
      const input = container.querySelector('input') as HTMLInputElement;
      await act(async () => {
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      });
      expect(signals.map((s) => s.aborted)).toEqual([true]);
    });
  });
});

describe("the search page's error page", () => {
  it('covers an outage as well as a search that ran too long', async () => {
    await act(async () => root.render(<SearchError error={new Error('x')} reset={() => undefined} />));
    expect(container.textContent).toContain('This search did not finish.');
    expect(container.textContent).toContain('temporarily unavailable');
    expect(container.textContent).toContain('Try again');
  });
});
