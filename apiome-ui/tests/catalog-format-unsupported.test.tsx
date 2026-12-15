/**
 * A catalog item in a removed format stays readable, read-only (#8015).
 *
 * Apiome removed the mainframe record-layout formats (COBOL copybook, PL/I, IMS, Natural DDM,
 * VSAM IDCAMS, CICS BMS). apiome-rest marks an item stored in one of them with
 * `formatSupported: false`. This suite pins what the UI does with that flag:
 *
 *  - `isFormatSupported` reads only an explicit `false` as unsupported;
 *  - the detail page shows the "Format no longer supported" notice, withdraws every verb that
 *    converts, exports, re-imports, refreshes, lints or edits the item, and keeps View code and
 *    the original-source download;
 *  - the list row's menu offers the same read-only set;
 *  - a supported item is untouched.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn() }),
  useSearchParams: () => new URLSearchParams(''),
}));

jest.mock('@lib/auth/session-client', () => ({
  useAuthSession: () => ({ data: { user: { current_tenant_id: 'tenant-1' } } }),
}));

// The Test bench's Monaco payload editor is irrelevant here; stub it to a plain textarea.
jest.mock('@monaco-editor/react', () => ({
  __esModule: true,
  default: (props: { value?: string; options?: { ariaLabel?: string } }) => (
    <textarea readOnly aria-label={props.options?.ariaLabel ?? 'Editor content'} value={props.value ?? ''} />
  ),
}));

// The viewer is an Owner: every verb the role allows is on offer, so what disappears is the format's doing.
jest.mock('../src/app/components/ade/access/useMyPermissions', () => ({
  ...jest.requireActual('../src/app/components/ade/access/useMyPermissions'),
  useMyPermissions: () => ({ status: 'ready', can: () => true, isAdmin: true }),
}));

import { CatalogItemDetailClient } from '../src/app/ade/dashboard/api-library/[id]/CatalogItemDetailClient';
import { catalogDetailActions } from '../src/app/components/ade/catalog/detail/catalogItemView';
import { catalogRowActions, type CatalogItem } from '../src/app/components/ade/catalog/catalogModel';
import {
  FORMAT_UNSUPPORTED_DESCRIPTION,
  FORMAT_UNSUPPORTED_TITLE,
  isFormatSupported,
} from '../src/app/utils/catalog-item-format-supported';

const ITEM_ID = 'c0b01000-0000-4000-8000-000000000001';

/** A COBOL copybook imported before #8015 removed the format. */
const COPYBOOK_ITEM = {
  id: ITEM_ID,
  name: 'Payment record',
  slug: 'payment-record',
  description: 'Imported from a COBOL copybook.',
  enabled: true,
  deleted_at: null,
  created_at: '2026-06-01T00:00:00.000Z',
  updated_at: '2026-06-20T12:00:00.000Z',
  qualityScore: 71,
  qualityGrade: 'C',
  publishable: false,
  sourceFormat: 'cobolcopybook',
  protocol: 'data-schema',
  formatSupported: false,
  formatMetadata: { sourceLabel: 'payment.cpy', inputKind: 'file' },
  summary: { services: 0, operations: 0, types: 4, channels: 0 },
  source: { kind: 'file', label: 'payment.cpy', uri: null, hasContent: true, downloadable: true },
  relatedArtifacts: [],
};

/** The same shape in a format Apiome still supports. */
const AVRO_ITEM = {
  ...COPYBOOK_ITEM,
  name: 'Payment schema',
  slug: 'payment-schema',
  description: 'Imported from an Avro schema.',
  sourceFormat: 'avro',
  formatSupported: true,
  formatMetadata: { sourceLabel: 'payment.avsc', inputKind: 'file' },
  source: { kind: 'file', label: 'payment.avsc', uri: null, hasContent: true, downloadable: true },
};

const originalFetch = global.fetch;

/** Serve the detail read; every other read the panes make answers an empty success. */
function mockReads(item: unknown) {
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === `/api/catalog/${encodeURIComponent(ITEM_ID)}`) {
      return { ok: true, status: 200, json: async () => ({ success: true, item }) } as Response;
    }
    if (url === `/api/catalog/${encodeURIComponent(ITEM_ID)}/source`) {
      return { ok: true, status: 200, text: async () => '       01  PAYMENT-RECORD.\n' } as Response;
    }
    return { ok: true, status: 200, json: async () => ({ success: true }) } as Response;
  }) as unknown as typeof fetch;
}

async function renderDetail(item: { name: string }) {
  mockReads(item);
  render(<CatalogItemDetailClient itemId={ITEM_ID} />);
  await waitFor(() =>
    expect(screen.getByRole('heading', { level: 1, name: new RegExp(item.name) })).toBeInTheDocument(),
  );
}

afterEach(() => {
  global.fetch = originalFetch;
  jest.clearAllMocks();
});

describe('isFormatSupported', () => {
  it('reads only an explicit false as unsupported', () => {
    expect(isFormatSupported({ formatSupported: false })).toBe(false);
    expect(isFormatSupported({ formatSupported: true })).toBe(true);
  });

  it('treats a missing flag as supported, so an older REST response loses nothing', () => {
    expect(isFormatSupported({})).toBe(true);
    expect(isFormatSupported({ formatSupported: null })).toBe(true);
    expect(isFormatSupported(null)).toBe(true);
    expect(isFormatSupported(undefined)).toBe(true);
  });
});

describe('the header verbs for a removed format', () => {
  it('keeps only View code', () => {
    const actions = catalogDetailActions(COPYBOOK_ITEM);
    expect(actions.viewCode.shown).toBe(true);
    for (const verb of [
      'convert',
      'export',
      'exportStudio',
      'categorize',
      'refresh',
      'reupload',
      'dismissDrift',
      'upgradeOpenapi',
    ] as const) {
      expect({ verb, shown: actions[verb].shown }).toEqual({ verb, shown: false });
    }
  });

  it('leaves a supported item, and one without the flag, as they were', () => {
    for (const item of [AVRO_ITEM, { ...AVRO_ITEM, formatSupported: undefined }]) {
      const actions = catalogDetailActions(item);
      expect(actions.convert.shown).toBe(true);
      expect(actions.export.shown).toBe(true);
      expect(actions.categorize.shown).toBe(true);
      expect(actions.refresh.shown).toBe(true);
      expect(actions.reupload.shown).toBe(true);
    }
  });
});

describe('the list row menu for a removed format', () => {
  const row = { ...COPYBOOK_ITEM, tenant_id: 'tenant-1' } as unknown as CatalogItem;

  it('offers Details, View versions and Delete, and nothing that lints, exports, converts or edits', () => {
    expect(catalogRowActions(row)).toMatchObject({
      details: true,
      versions: true,
      delete: true,
      lint: false,
      export: false,
      exportStudio: false,
      convert: false,
      categorize: false,
    });
  });

  it('offers every verb for a supported row', () => {
    expect(catalogRowActions({ ...row, formatSupported: true })).toMatchObject({
      lint: true,
      export: true,
      convert: true,
      categorize: true,
    });
  });
});

describe('the detail page of a COBOL copybook item (formatSupported: false)', () => {
  it('shows the "Format no longer supported" notice', async () => {
    await renderDetail(COPYBOOK_ITEM);
    const notice = screen.getByTestId('catalog-format-unsupported');
    expect(notice).toHaveAttribute('role', 'status');
    expect(within(notice).getByText('Format no longer supported')).toBeInTheDocument();
    expect(FORMAT_UNSUPPORTED_TITLE).toBe('Format no longer supported');
    expect(notice).toHaveTextContent(FORMAT_UNSUPPORTED_DESCRIPTION);
  });

  it('withdraws convert, export and categorize from the header', async () => {
    await renderDetail(COPYBOOK_ITEM);
    expect(screen.queryByTestId('catalog-detail-convert')).toBeNull();
    expect(screen.queryByTestId('catalog-detail-export')).toBeNull();
    expect(screen.queryByTestId('catalog-detail-categorize')).toBeNull();
    // The lint and quality orbs still print the last score, but no longer open a report.
    expect(within(screen.getByTestId('catalog-detail-lint-orb')).queryByRole('button')).toBeNull();
    expect(screen.getByTestId('catalog-detail-lint-orb').tagName).not.toBe('BUTTON');
    expect(screen.getByTestId('catalog-detail-quality-orb').tagName).not.toBe('BUTTON');
  });

  it('keeps the original source: a download in the notice, and View code', async () => {
    await renderDetail(COPYBOOK_ITEM);
    const download = within(screen.getByTestId('catalog-format-unsupported')).getByTestId(
      'catalog-format-unsupported-download',
    );
    expect(download).toHaveAttribute('href', `/api/catalog/${ITEM_ID}/source`);
    expect(download).toHaveAttribute('download');
    expect(download).toHaveTextContent('Download original source');

    fireEvent.click(screen.getByTestId('catalog-detail-view-code'));
    expect(screen.getByTestId('catalog-detail-tab-source')).toHaveAttribute('aria-selected', 'true');
    // The Source & code pane still reads the original through `GET /api/catalog/{id}/source`.
    const pane = screen.getByTestId('catalog-detail-pane-source');
    const sourceDownload = await within(pane).findByTestId('catalog-detail-download');
    expect(sourceDownload).toHaveAttribute('href', `/api/catalog/${ITEM_ID}/source`);
    await waitFor(() =>
      expect(global.fetch).toHaveBeenCalledWith(`/api/catalog/${ITEM_ID}/source`),
    );
    await waitFor(() => expect(within(pane).queryByText(/loading/i)).toBeNull());
  });

  it('says the format is no longer linted instead of running the lint pane', async () => {
    await renderDetail(COPYBOOK_ITEM);
    expect(screen.getByTestId('catalog-detail-lint-unsupported')).toHaveTextContent(
      'Apiome no longer lints this format.',
    );
    expect(screen.queryByTestId('catalog-detail-lint')).toBeNull();
  });
});

describe('the detail page of a supported item', () => {
  it('shows no notice and keeps convert and export', async () => {
    await renderDetail(AVRO_ITEM);
    expect(screen.queryByTestId('catalog-format-unsupported')).toBeNull();
    expect(screen.queryByTestId('catalog-detail-lint-unsupported')).toBeNull();
    expect(screen.getByTestId('catalog-detail-convert')).toBeInTheDocument();
    expect(screen.getByTestId('catalog-detail-export')).toBeInTheDocument();
    expect(screen.getByTestId('catalog-detail-view-code')).toBeInTheDocument();
  });

  it('treats an item without the flag as supported', async () => {
    const { formatSupported: _omitted, ...withoutFlag } = AVRO_ITEM;
    void _omitted;
    await renderDetail(withoutFlag);
    expect(screen.queryByTestId('catalog-format-unsupported')).toBeNull();
    expect(screen.getByTestId('catalog-detail-convert')).toBeInTheDocument();
  });
});
