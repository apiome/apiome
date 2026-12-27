// @vitest-environment jsdom
/**
 * The results page's pager (RCB-21, #7600): it ends at the last page that can be opened, and says so
 * when there are more results than it can reach.
 */
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { push } = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push, prefetch: () => undefined }) }));

import { emptySearchResponse, type CatalogSearchHit, type CatalogSearchResponse } from '../../../lib/search/hits';
import { SEARCH_MAX_PAGE, SEARCH_PAGE_SIZE, resolveSearchRequest } from '../../../lib/search/params';
import { SearchClient } from '../search/SearchClient';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const HIT: CatalogSearchHit = {
  hit_id: 'org:1',
  hit_type: 'organization',
  tenant_slug: 'acme',
  tenant_name: 'Acme',
  project_slug: null,
  project_name: null,
  version_slug: null,
  published_at: null,
  title: 'Acme',
  snippet: '',
  subtitle: null,
  method: null,
  path: null,
  anchor_key: null,
  source_format: null,
  paradigm: null,
  rank: 1,
  name_key: 'Acme',
  severity: null,
};

/** The note under the pager of a search with more results than its pages hold. */
const CUT_NOTE = 'Only the first 1,000 results can be opened. Narrow the search to see the rest.';

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  push.mockReset();
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

/** Render one page of a search, whose response is `overrides` over 3,214 exactly counted hits. */
async function open(page: number, overrides: Partial<CatalogSearchResponse> = {}) {
  const response: CatalogSearchResponse = {
    ...emptySearchResponse(page, SEARCH_PAGE_SIZE),
    total: 3214,
    totalAllKinds: 3214,
    truncated: true,
    pageCount: SEARCH_MAX_PAGE,
    rows: [HIT],
    ...overrides,
  };
  const request = resolveSearchRequest({ q: 'id', page: String(page) });
  await act(async () => root.render(<SearchClient request={request} response={response} mcpHits={null} mcpQuery="id" />));
}

const pager = () => container.querySelector('nav[aria-label="Pagination"]')!;
const pagerButton = (label: string) =>
  [...pager().querySelectorAll('button')].find((b) => b.textContent?.trim() === label) as HTMLButtonElement;

describe('the search pager', () => {
  it('stops at the last page that can be opened, and says there is more', async () => {
    await open(SEARCH_MAX_PAGE);
    expect(pagerButton('Next →').disabled).toBe(true);
    expect(pagerButton(String(SEARCH_MAX_PAGE)).getAttribute('aria-current')).toBe('page');
    expect(container.textContent).toContain(CUT_NOTE);
  });

  it('leads to that page from the first one', async () => {
    await open(1);
    await act(async () => pagerButton(String(SEARCH_MAX_PAGE)).click());
    expect(push).toHaveBeenCalledWith(`/search?q=id&page=${SEARCH_MAX_PAGE}`);
  });

  it('shows an exact total as it is, and "More than" only for a floor', async () => {
    await open(1);
    expect(container.textContent).toContain('3,214 results');
    expect(container.textContent).not.toContain('More than');
    await open(1, { totalIsFloor: true });
    expect(container.textContent).toContain('More than 3,214 results');
  });

  it('has no note when every result can be opened', async () => {
    await open(2, { total: 60, totalAllKinds: 60, truncated: false, pageCount: 3 });
    expect(pagerButton('Next →').disabled).toBe(false);
    expect(container.textContent).not.toContain('Narrow the search to see the rest');
  });

  it('has no note on a tab that fits, though another kind was cut', async () => {
    await open(2, { total: 60, truncated: true, totalIsFloor: true, pageCount: 3 });
    expect(container.textContent).not.toContain('Narrow the search to see the rest');
  });
});
