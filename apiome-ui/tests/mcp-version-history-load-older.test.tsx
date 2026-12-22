/**
 * RCU-50 (#7854): the Versions tab used to stop silently at the first 200 snapshots — the BFF
 * forwarded no cursor and the UI never read `has_more`. It now offers "Load older versions" while
 * the history has more, and appends each older page to the timeline.
 */
import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';

import McpVersionHistory from '../src/app/ade/dashboard/mcp/[endpointId]/McpVersionHistory';

const ENDPOINT_ID = '11111111-1111-4111-8111-111111111111';
const V3 = '33333333-3333-4333-8333-333333333333';
const V2 = '22222222-2222-4222-8222-222222222222';
const V1 = '11111111-1111-4111-8111-000000000001';

const base = {
  endpoint_id: ENDPOINT_ID,
  server_name: 'acme',
  server_title: null,
  server_version: '1.0.0',
  protocol_version: '2025-06-18',
  change_counts: { added: 1, removed: 0, modified: 0 },
};

const newestPage = {
  success: true,
  versions: [
    { ...base, id: V3, version_seq: 3, version_tag: '2026-07-06', is_current: true },
    { ...base, id: V2, version_seq: 2, version_tag: '2026-06-01', is_current: false },
  ],
  has_more: true,
  next_cursor: 'eyJrIjpbMl19',
};

const olderPage = {
  success: true,
  versions: [{ ...base, id: V1, version_seq: 1, version_tag: '2026-05-01', is_current: false }],
  has_more: false,
  next_cursor: null,
};

function jsonResponse(body: unknown, ok = true, status = 200) {
  return { ok, status, statusText: ok ? 'OK' : 'Error', json: async () => body } as Response;
}

/** Route the history pages and answer every compare with an empty diff. */
function routeFetch(older: () => Response = () => jsonResponse(olderPage)) {
  global.fetch = jest.fn(async (url: string) => {
    if (url.includes('/versions/compare')) {
      return jsonResponse({
        success: true,
        base: { id: V2, version_seq: 2, version_tag: null, surface_fingerprint: 'a' },
        target: { id: V3, version_seq: 3, version_tag: null, surface_fingerprint: 'b' },
        fingerprint_changed: true,
        counts: { added: 0, removed: 0, modified: 0 },
        changes: [],
      });
    }
    if (url.endsWith('/versions?cursor=eyJrIjpbMl19')) return older();
    if (url.endsWith('/versions')) return jsonResponse(newestPage);
    throw new Error(`unexpected fetch: ${url}`);
  }) as jest.Mock;
}

/** How many snapshot rows the timeline shows. */
function timelineCount(): number {
  return screen.getAllByRole('checkbox').length;
}

afterEach(() => jest.clearAllMocks());

describe('McpVersionHistory — load older versions (RCU-50)', () => {
  it('appends the next page and hides the control once the history is complete', async () => {
    routeFetch();
    render(<McpVersionHistory endpointId={ENDPOINT_ID} />);

    const button = await screen.findByTestId('mcp-versions-load-older');
    expect(timelineCount()).toBe(2);

    await userEvent.click(button);

    await waitFor(() => expect(timelineCount()).toBe(3));
    expect(screen.queryByTestId('mcp-versions-load-older')).not.toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith(
      `/api/mcp/endpoints/${ENDPOINT_ID}/versions?cursor=eyJrIjpbMl19`,
      expect.anything(),
    );
  });

  it('keeps the timeline and reports a failed page', async () => {
    routeFetch(() => jsonResponse({ success: false, error: 'Upstream down' }, false, 502));
    render(<McpVersionHistory endpointId={ENDPOINT_ID} />);

    await userEvent.click(await screen.findByTestId('mcp-versions-load-older'));

    expect(await screen.findByRole('alert')).toHaveTextContent('Upstream down');
    expect(timelineCount()).toBe(2);
    expect(screen.getByTestId('mcp-versions-load-older')).toBeEnabled();
  });

  it('offers no control when the first page is the whole history', async () => {
    global.fetch = jest.fn(async (url: string) => {
      if (url.includes('/versions/compare')) return jsonResponse({ success: true, changes: [] });
      return jsonResponse({ ...newestPage, has_more: false, next_cursor: null });
    }) as jest.Mock;
    render(<McpVersionHistory endpointId={ENDPOINT_ID} />);
    await screen.findByTestId('mcp-version-timeline');
    expect(screen.queryByTestId('mcp-versions-load-older')).not.toBeInTheDocument();
  });
});
