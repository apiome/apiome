/**
 * CatalogImportDialog — auto-detect confidence + paradigm + routing note (MFI-26.3, #4096).
 *
 * These tests cover the detect-step surface:
 *  1. After source input, the step shows "Auto-detected: <format>", the confidence, AND the paradigm
 *     ("· paradigm Graph"), plus a routing note whose destination matches the eventual
 *     routing_decision (catalog for GraphQL; Projects for the OpenAPI control).
 *  2. Ambiguous detection is surfaced: the close cluster is listed and the top pick is called out as
 *     an assumption.
 *
 * Detection is mocked via `/api/import/detect`; the registry (`/api/import/sources`) is served too.
 */

import fs from 'node:fs';
import path from 'node:path';

import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { jest } from '@jest/globals';

import { CatalogImportDialog } from '../src/app/components/ade/dashboard/catalog/CatalogImportDialog';
import type { ImportSourceDescriptor } from '../src/app/components/ade/dashboard/importSourceCatalog';
import {
  resetFormatMaturity,
  setFormatMaturityRows,
} from '../src/app/components/ui/formatMaturityStore';
import { FIXTURE_FORMAT_MATURITY } from './helpers/format-maturity-fixture';

const SOURCES: ImportSourceDescriptor[] = [
  {
    key: 'graphql',
    label: 'GraphQL',
    description: 'Import a GraphQL schema from SDL or live endpoint introspection.',
    icon: 'waypoints',
    paradigm: 'graph',
    input_kinds: ['file', 'url', 'paste', 'discovery'],
    supports_live_discovery: true,
    formats: ['graphql'],
    available: true,
  },
];

/** Route the registry + a supplied detection response through one fetch mock. */
function mockFetch(detection: unknown): jest.Mock {
  return jest.fn((input: unknown) => {
    const url = typeof input === 'string' ? input : String(input);
    if (url.includes('/api/import/sources')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ success: true, sources: SOURCES }) });
    }
    if (url.includes('/api/import/detect')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(detection) });
    }
    return Promise.resolve({ ok: false, json: () => Promise.resolve({}) });
  }) as unknown as jest.Mock;
}

/** Drive Source → Detect by pasting content and detecting it. */
async function pasteAndDetect(text = 'type Query { hello: String }') {
  fireEvent.click(screen.getByTestId('catalog-import-source-paste'));
  fireEvent.change(screen.getByLabelText('Source content'), { target: { value: text } });
  fireEvent.click(screen.getByRole('button', { name: /detect pasted source/i }));
  await waitFor(() => expect(screen.getByText(/Auto-detected:/i)).toBeInTheDocument());
}

describe('CatalogImportDialog — detect confidence + paradigm + routing (MFI-26.3)', () => {
  afterEach(() => jest.restoreAllMocks());

  it('shows confidence and paradigm, and routes GraphQL to the catalog', async () => {
    global.fetch = mockFetch({
      matched: true,
      detected: { format: 'graphql', confidence: 0.95, reason: 'SDL type definitions', importable: true },
    }) as unknown as typeof fetch;

    render(<CatalogImportDialog open onClose={jest.fn()} />);
    await waitFor(() =>
      expect(global.fetch).toHaveBeenCalledWith('/api/import/sources', expect.anything()),
    );
    await pasteAndDetect();

    // Confidence + paradigm both shown.
    expect(screen.getByText(/95% confidence/i)).toBeInTheDocument();
    expect(screen.getByText(/paradigm Graph/i)).toBeInTheDocument();
    // Routing note matches the eventual routing_decision (catalog).
    expect(screen.getByText(/Routing decision → API Library/i)).toBeInTheDocument();
    // No ambiguity notice for a confident single match.
    expect(screen.queryByTestId('detect-ambiguous')).not.toBeInTheDocument();
  });

  it('routes the OpenAPI control to Projects with a REST paradigm', async () => {
    global.fetch = mockFetch({
      matched: true,
      detected: { format: 'openapi-3.1', confidence: 0.99, reason: '`openapi: 3.1.0` marker', importable: true },
    }) as unknown as typeof fetch;

    render(<CatalogImportDialog open onClose={jest.fn()} />);
    await waitFor(() =>
      expect(global.fetch).toHaveBeenCalledWith('/api/import/sources', expect.anything()),
    );
    await pasteAndDetect('openapi: 3.1.0');

    expect(screen.getByText(/paradigm REST/i)).toBeInTheDocument();
    expect(screen.getByText(/Routing decision → Projects/i)).toBeInTheDocument();

    // Continue cannot import it here, so the card says where to go and links there (#7060).
    const note = screen.getByTestId('catalog-import-routing-projects');
    expect(note).toHaveTextContent('This dialog does not import it. Use Import on the Projects page.');
    expect(within(note).getByRole('link', { name: 'Open Projects' })).toHaveAttribute(
      'href',
      '/ade/dashboard/projects',
    );
  });

  it('offers no Projects link for a source the catalog stores', async () => {
    global.fetch = mockFetch({
      matched: true,
      detected: { format: 'graphql', confidence: 0.95, reason: 'SDL type definitions', importable: true },
    }) as unknown as typeof fetch;

    render(<CatalogImportDialog open onClose={jest.fn()} />);
    await waitFor(() =>
      expect(global.fetch).toHaveBeenCalledWith('/api/import/sources', expect.anything()),
    );
    await pasteAndDetect();

    expect(screen.queryByTestId('catalog-import-routing-projects')).not.toBeInTheDocument();
  });

  it('surfaces ambiguous detection with the close cluster', async () => {
    global.fetch = mockFetch({
      matched: true,
      detected: { format: 'graphql', confidence: 0.55, reason: 'GraphQL SDL keyword', importable: true },
      ambiguous: true,
      ambiguous_candidates: [
        { format: 'graphql', confidence: 0.55, importable: true },
        { format: 'protobuf', confidence: 0.52, importable: true },
      ],
    }) as unknown as typeof fetch;

    render(<CatalogImportDialog open onClose={jest.fn()} />);
    await waitFor(() =>
      expect(global.fetch).toHaveBeenCalledWith('/api/import/sources', expect.anything()),
    );
    await pasteAndDetect();

    const notice = screen.getByTestId('detect-ambiguous');
    expect(notice).toBeInTheDocument();
    expect(screen.getByTestId('format-override-select')).toBeInTheDocument();
    // The selected format is named; the *other* candidate is listed (not the selected one twice).
    expect(notice).toHaveTextContent(/using GraphQL/i);
    expect(notice).toHaveTextContent(/Protobuf/i);
  });

  it('lets the user override an ambiguous format and updates routing', async () => {
    global.fetch = mockFetch({
      matched: true,
      detected: { format: 'graphql', confidence: 0.55, reason: 'GraphQL SDL keyword', importable: true },
      ambiguous: true,
      ambiguous_candidates: [
        { format: 'graphql', confidence: 0.55, importable: true },
        { format: 'protobuf', confidence: 0.52, importable: true },
      ],
    }) as unknown as typeof fetch;

    render(<CatalogImportDialog open onClose={jest.fn()} />);
    await waitFor(() =>
      expect(global.fetch).toHaveBeenCalledWith('/api/import/sources', expect.anything()),
    );
    await pasteAndDetect();

    expect(screen.getByText(/Routing decision → API Library/i)).toBeInTheDocument();
    expect(screen.getByText(/paradigm Graph/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/import as format/i), { target: { value: 'protobuf' } });

    expect(screen.getByText(/Import format: Protobuf/i)).toBeInTheDocument();
    expect(screen.getByText(/paradigm RPC/i)).toBeInTheDocument();
    expect(screen.getByText(/Routing decision → API Library/i)).toBeInTheDocument();
  });
});

/**
 * FMT-2 (#8018): the detect step labels a beta format before it is imported, and says nothing
 * for a stable one. The beta render is also the docs fixture `catalog-detect-beta.html`, written
 * into `e2e/fixtures/hive-import-wizard/` when `IMPORT_WIZARD_FIXTURE_DUMP=1` is set.
 */
describe('CatalogImportDialog — format maturity (FMT-2)', () => {
  beforeEach(() => setFormatMaturityRows(FIXTURE_FORMAT_MATURITY));
  afterEach(() => {
    resetFormatMaturity();
    jest.restoreAllMocks();
  });

  it('badges a beta format on the detect step (and writes the docs fixture on request)', async () => {
    global.fetch = mockFetch({
      matched: true,
      detected: { format: 'raml', confidence: 0.97, reason: '`#%RAML 1.0` header', importable: true },
    }) as unknown as typeof fetch;

    render(<CatalogImportDialog open onClose={jest.fn()} />);
    await waitFor(() =>
      expect(global.fetch).toHaveBeenCalledWith('/api/import/sources', expect.anything()),
    );
    await pasteAndDetect('#%RAML 1.0\ntitle: Payments API\nversion: v2\n/payments:\n  get:\n');

    const badges = screen.getAllByTestId('format-maturity-badge');
    expect(badges.length).toBeGreaterThan(0);
    expect(badges[0]).toHaveTextContent('Beta');

    const html = (document.querySelector('.imp-wizard') as HTMLElement).outerHTML;
    if (process.env.IMPORT_WIZARD_FIXTURE_DUMP !== '1') return;
    const out = path.join(__dirname, '..', 'e2e', 'fixtures', 'hive-import-wizard');
    fs.mkdirSync(out, { recursive: true });
    fs.writeFileSync(path.join(out, 'catalog-detect-beta.html'), html);
  });

  it('shows no badge for a stable format', async () => {
    global.fetch = mockFetch({
      matched: true,
      detected: { format: 'graphql', confidence: 0.95, reason: 'SDL type definitions', importable: true },
    }) as unknown as typeof fetch;

    render(<CatalogImportDialog open onClose={jest.fn()} />);
    await waitFor(() =>
      expect(global.fetch).toHaveBeenCalledWith('/api/import/sources', expect.anything()),
    );
    await pasteAndDetect();

    expect(screen.queryByTestId('format-maturity-badge')).not.toBeInTheDocument();
  });
});
