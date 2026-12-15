/**
 * The redesigned Catalog item detail, rendered (HIVE-7.2, #5319).
 *
 * `tests/catalog-item-view.test.ts` pins the decisions this screen makes and
 * `tests/catalog-item-detail-css.test.ts` pins the declarations that paint them. This suite is
 * the third leg: it mounts the real screen against a mocked read and pins the things only a
 * render can answer — that the page chrome is `Page`/`PageHeader`/`PageBody`, that the eight
 * panes exist with their ARIA wiring, that the deleted state actually removes the two writing
 * verbs, that the converted strip strikes a dead target through, and that the tab counts
 * appear only once the panes that own them have loaded.
 *
 * It also writes the browser fixtures `e2e/hive-catalog-item.spec.ts` measures, so what is
 * measured there is exactly what these components compose.
 */

import * as fs from 'fs';
import * as path from 'path';
import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import userEvent from '@testing-library/user-event';

const mockPush = jest.fn();
let mockSearch = '';
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush }),
  useSearchParams: () => new URLSearchParams(mockSearch),
}));

jest.mock('@lib/auth/session-client', () => ({
  useAuthSession: () => ({ data: { user: { current_tenant_id: 'tenant-1' } } }),
}));

// The Test bench's Monaco payload editor is irrelevant here; stub it to a plain textarea.
jest.mock('@monaco-editor/react', () => ({
  __esModule: true,
  // Labelled the way Monaco labels its own input: `options.ariaLabel`, else "Editor content".
  default: (props: { value?: string; options?: { ariaLabel?: string } }) => (
    <textarea readOnly aria-label={props.options?.ariaLabel ?? 'Editor content'} value={props.value ?? ''} />
  ),
}));

import { CatalogItemDetailClient } from '../src/app/ade/dashboard/api-library/[id]/CatalogItemDetailClient';
import { CatalogFormatDetailPanel } from '@/app/components/ade/dashboard/catalog/CatalogFormatDetailPanel';
import { resetFormatCapabilitiesCache } from '@/app/components/ade/dashboard/catalog/useFormatCapabilities';
import type { AnalysisRecord } from '@/app/utils/catalog-payload-analysis';
import {
  AVAILABLE_SUMMARY,
  REGISTRY_SNAPSHOT,
  x12ScannedRecord,
} from './helpers/payload-analysis-fixture';
import { resetFormatMaturity, setFormatMaturityRows } from '../src/app/components/ui/formatMaturityStore';
import { FIXTURE_FORMAT_MATURITY } from './helpers/format-maturity-fixture';

// These suites cover the screen as an Owner; what each role is offered is
// tests/permission-matrix-ui.test.tsx (RC6-H5, #6212).
jest.mock('../src/app/components/ade/access/useMyPermissions', () => ({
  ...jest.requireActual('../src/app/components/ade/access/useMyPermissions'),
  useMyPermissions: () => ({ status: 'ready', can: () => true, isAdmin: true }),
}));

/** The mockup's item: an X12 interchange, scored B, already converted once. */
const ITEM = {
  id: 'c3a5e1f0-0000-4000-8000-000000000001',
  name: 'Claims 837P',
  slug: 'claims-837p',
  description:
    'Professional healthcare claim interchange from the Contoso Health clearinghouse (005010X222A1).',
  enabled: true,
  deleted_at: null,
  created_at: '2026-08-12T14:40:00.000Z',
  updated_at: '2026-08-15T09:41:00.000Z',
  creator_name: 'Ada Lovelace',
  creator_email: 'ada@example.com',
  qualityScore: 84,
  qualityGrade: 'B',
  publishable: false,
  sourceFormat: 'x12',
  protocol: 'data-schema',
  formatMetadata: {
    sourceLabel: 'claims-837p-sample.edi',
    inputKind: 'file',
    importJobId: 'job_2c9f4a71',
    // MFI-25.8: what the import now records for the Toolchain & routing column.
    fingerprint: 'sha256:9a41f07be2d35c18a6e0b4f7d2c19e85c2e0',
    routingReason: 'x12 is OpenAPI-worthy but not OpenAPI (1 operation(s), 27 type(s), 0 channel(s)) → library item.',
  },
  toolVersions: { 'x12-adapter': '1.4.0', pyx12: '3.1.0' },
  // MFI-6.3: the header shows the item's domain and tags.
  paradigm: 'data_schema',
  domain: 'healthcare',
  tags: ['claims', 'hipaa', 'x12'],
  summary: { services: 1, operations: 1, types: 27, channels: null },
  source: {
    kind: 'file',
    label: 'claims-837p-sample.edi',
    uri: 'upload://claims-837p-sample.edi',
    hasContent: true,
    downloadable: true,
  },
  conversion: {
    projectId: 'proj_5c0d21',
    projectName: 'Claims 837P (OpenAPI)',
    versionId: 'ver_5c0d21',
    reconverted: true,
  },
  parsed: [
    {
      title: 'Types',
      subtitle: 'Loops and segments of the 837P transaction set',
      entities: [
        {
          name: 'Loop2300_Claim',
          tag: 'OBJECT',
          meta: 'CLM · HI · DTP',
          fields: [
            {
              name: 'patientControlNumber',
              type: 'string',
              description: "CLM01 — provider's claim id",
              required: true,
            },
            {
              name: 'totalChargeAmount',
              type: 'decimal',
              description: 'CLM02 — sum of service-line charges',
              required: true,
            },
            { name: 'placeOfService', type: 'CLM05 composite', description: null, required: false },
          ],
        },
        { name: 'ClaimFrequencyCode', tag: 'ENUM', meta: 'CLM05-3', fields: [] },
      ],
    },
  ],
  relatedArtifacts: [],
};

/** The Live refresh card's answer for an item with no refresh setting (MFI-31.1). */
const REFRESH_OFF = {
  itemId: ITEM.id,
  configured: false,
  cadence: 'off',
  adapter: null,
  endpoint: null,
  options: {},
  authType: 'none',
  hasCredential: false,
  status: 'never',
  lastCheckedAt: null,
  lastSuccessAt: null,
  lastFailureAt: null,
  lastError: null,
  lastFingerprint: null,
  consecutiveFailures: 0,
  nextCheckAt: null,
  tenantEnabled: true,
  adapters: ['graphql', 'grpc'],
};

/** Route every read this screen makes; `/api/catalog/{id}`, its lint and its refresh answer. */
function mockReads(item: unknown, ok = true, refresh: unknown = REFRESH_OFF) {
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === `/api/catalog/${encodeURIComponent(ITEM.id)}/refresh`) {
      return { ok: true, status: 200, json: async () => refresh } as Response;
    }
    if (url === `/api/catalog/${encodeURIComponent(ITEM.id)}`) {
      return {
        ok,
        json: async () =>
          ok ? { success: true, item } : { success: false, error: 'Library item not found.' },
      } as Response;
    }
    if (url.includes('/lint')) {
      return {
        ok: true,
        json: async () => ({
          success: true,
          versionId: 'ver_5c0d21',
          score: 84,
          grade: 'B',
          findings: [],
          categories: null,
        }),
      } as Response;
    }
    return { ok: true, json: async () => ({ success: true }) } as Response;
  }) as unknown as typeof fetch;
}

/** Render the screen and wait for its heading. */
async function renderDetail(item: unknown = ITEM) {
  mockReads(item);
  const view = render(<CatalogItemDetailClient itemId={ITEM.id} />);
  await waitFor(() =>
    expect(screen.getByRole('heading', { level: 1, name: /Claims 837P/ })).toBeInTheDocument(),
  );
  return view;
}

/** An X12 item uploaded 151 days ago, past the default 90-day threshold (RAR-6.2). */
const STALE_UPLOAD = {
  itemId: ITEM.id,
  eligible: true,
  stale: true,
  staleAfterDays: 90,
  uploadedAt: '2026-06-01T09:30:00Z',
  ageDays: 151,
  versionId: 'ver_5c0d21',
  versionLabel: '1.0.0',
  sourceLabel: 'claims-837p-sample.edi',
  spec: {
    specSchemaVersion: 1,
    sourceKind: 'x12',
    options: { apply_naming_convention: true, class_naming_convention: 'camelCase' },
  },
};

/** Route the screen's reads as {@link mockReads} does, with the upload route answering `upload`. */
function mockReadsWithUpload(item: unknown, upload: unknown) {
  mockReads(item);
  const reads = global.fetch as jest.Mock;
  const base = reads.getMockImplementation()!;
  reads.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) =>
    String(input) === `/api/catalog/${encodeURIComponent(ITEM.id)}/upload`
      ? ({ ok: true, status: 200, json: async () => upload } as Response)
      : base(input, init),
  );
}

// The full tab set includes Dependencies and Subjects, which RC6 holds back with the dependency
// graph and the schema registry (lib/feature-release.ts): re-open them for these suites.
const PREVIEW_FEATURES = process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
beforeAll(() => {
  process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'dependency-graph,schema-registry';
});
afterAll(() => {
  if (PREVIEW_FEATURES === undefined) delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
  else process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = PREVIEW_FEATURES;
});

afterEach(() => {
  jest.restoreAllMocks();
  mockPush.mockReset();
  mockSearch = '';
});

describe('the page chrome', () => {
  it('is Page / PageHeader / PageBody, with the shell breadcrumb above the title', async () => {
    await renderDetail();
    expect(document.querySelector('.page')).not.toBeNull();
    expect(document.querySelector('.page-header')).not.toBeNull();
    expect(document.querySelector('.page-body')).not.toBeNull();

    const crumbs = screen.getByTestId('page-breadcrumb');
    expect(crumbs).toHaveTextContent('Home');
    expect(crumbs).toHaveTextContent('Bring in');
    expect(crumbs).toHaveTextContent('API Library');
  });

  it('carries the hex avatar, the status badge and the identity line', async () => {
    await renderDetail();
    // `.avatar-hex` is the honeycomb silhouette DESIGN.md §2 gives an identity mark.
    expect(document.querySelector('.page-header .avatar-hex')).not.toBeNull();
    expect(screen.getByTestId('catalog-detail-status')).toHaveTextContent('Active');
    expect(screen.getByText(/cat_c3a5e · claims-837p/)).toBeInTheDocument();
  });

  it('draws the format, protocol and source pills in the header meta row', async () => {
    await renderDetail();
    const meta = document.querySelector('.cid-meta')!;
    expect(within(meta as HTMLElement).getByTestId('format-pill')).toHaveTextContent(/X12/i);
    expect(within(meta as HTMLElement).getByTestId('protocol-pill')).toBeInTheDocument();
    expect(within(meta as HTMLElement).getByTestId('source-badge')).toBeInTheDocument();
  });

  it('links to the item’s contracts and to a check (SCT-6.7)', async () => {
    mockReads(ITEM);
    const reads = global.fetch as jest.Mock;
    const base = reads.getMockImplementation()!;
    reads.mockImplementation(async (input: RequestInfo | URL) =>
      String(input) === `/api/contracts/runs/by-version?project=${encodeURIComponent(ITEM.id)}`
        ? ({ ok: true, json: async () => ({ success: true, contracts: 1, verdict: 'passed', versions: [] }) } as Response)
        : base(input),
    );
    const { unmount } = render(<CatalogItemDetailClient itemId={ITEM.id} />);
    const contracts = await screen.findByTestId('catalog-detail-contracts');
    expect(contracts).toHaveTextContent('1 contractPassed');
    expect(contracts).toHaveAttribute('href', '/ade/dashboard/contracts/contracts?project=claims-837p');
    // An EDI item has no HTTP operation to check against; a REST one does.
    expect(screen.queryByTestId('catalog-detail-check')).not.toBeInTheDocument();
    unmount();
    await renderDetail({ ...ITEM, paradigm: 'rest' });
    expect(screen.getByTestId('catalog-detail-check')).toHaveAttribute('href', '/ade/dashboard/contracts/check?project=claims-837p');
  });

  it('gives the header exactly one primary action — Convert', async () => {
    await renderDetail();
    // DESIGN.md §7: one ink-filled button per screen. Export and View code are outlines.
    const convert = screen.getByTestId('catalog-detail-convert');
    expect(convert).toHaveTextContent('Re-convert to OpenAPI Project');
    expect(screen.getByTestId('catalog-detail-export')).toBeInTheDocument();
    expect(screen.getByTestId('catalog-detail-view-code')).toBeInTheDocument();
  });

  it('draws both orbs, and opens the report each one names', async () => {
    await renderDetail();
    // A server-scored item sends the Quality orb to the itemized server report.
    fireEvent.click(screen.getByTestId('catalog-detail-quality-orb'));
    expect(await screen.findByText(/Quality & Lint report/i)).toBeInTheDocument();
  });
});

describe('the nine panes', () => {
  it('wires every tab to its panel and starts on Overview', async () => {
    await renderDetail();
    const tabs = screen.getAllByRole('tab');
    expect(tabs).toHaveLength(9);
    for (const tab of tabs) {
      const panel = document.getElementById(tab.getAttribute('aria-controls')!);
      expect(panel).not.toBeNull();
      expect(panel!.getAttribute('aria-labelledby')).toBe(tab.id);
    }
    expect(screen.getByTestId('catalog-detail-tab-overview')).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(screen.getByTestId('catalog-detail-pane-overview')).toBeVisible();
    expect(screen.getByTestId('catalog-detail-pane-versions')).not.toBeVisible();
  });

  it('adds a Subjects tab to a schema item only (CDG-4.5)', async () => {
    expect(screen.queryByTestId('catalog-detail-tab-subjects')).not.toBeInTheDocument();
    await renderDetail({ ...ITEM, sourceFormat: 'avro' });
    const tab = screen.getByTestId('catalog-detail-tab-subjects');
    expect(screen.getAllByRole('tab')).toHaveLength(10);
    fireEvent.click(tab);
    expect(tab).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByTestId('catalog-subjects-panel')).toBeVisible();
  });

  it('opens Overview when ?tab=subjects names an item without that tab', async () => {
    mockSearch = 'tab=subjects';
    await renderDetail();
    expect(screen.queryByTestId('catalog-detail-tab-subjects')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByTestId('catalog-detail-tab-overview')).toHaveAttribute('aria-selected', 'true'),
    );
  });

  it('moves selection and focus with the arrow keys, wrapping at the ends', async () => {
    await renderDetail();
    const first = screen.getByTestId('catalog-detail-tab-overview');
    first.focus();
    fireEvent.keyDown(first, { key: 'ArrowLeft' });
    // Wraps to the last tab.
    expect(screen.getByTestId('catalog-detail-tab-dependencies')).toHaveAttribute(
      'aria-selected',
      'true',
    );
    fireEvent.keyDown(screen.getByTestId('catalog-detail-tab-dependencies'), { key: 'Home' });
    expect(first).toHaveAttribute('aria-selected', 'true');
  });

  it('opens the pane a ?tab= deep link names', async () => {
    mockSearch = 'tab=provenance';
    await renderDetail();
    expect(screen.getByTestId('catalog-detail-pane-provenance')).toBeVisible();
  });

  it('lets a compatibility source link beat the ?tab= beside it', async () => {
    mockSearch = 'tab=lint&sourcePath=claims.edi&line=16';
    await renderDetail();
    expect(screen.getByTestId('catalog-detail-pane-source')).toBeVisible();
  });

  it('draws no count chip on a pane whose data has not loaded', async () => {
    await renderDetail();
    // Nothing has been opened, so Conversions / Lint & score / Versions carry no chip.
    for (const id of ['conversions', 'lint', 'versions']) {
      expect(screen.getByTestId(`catalog-detail-tab-${id}`).querySelector('.tab-count')).toBeNull();
    }
  });
});

describe('the keyboard path (RC6-H2, #6209)', () => {
  it('opens Convert to OpenAPI from the keyboard and returns focus to the button on Escape', async () => {
    await renderDetail();
    const user = userEvent.setup();
    const trigger = screen.getByTestId('catalog-detail-convert');
    trigger.focus();
    await user.keyboard('{Enter}');
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true));
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await waitFor(() => expect(trigger).toHaveFocus());
  });
});

describe('the Overview pane', () => {
  it('draws the four surface tiles and the composition bar they share a colour with', async () => {
    await renderDetail();
    const tiles = screen.getAllByTestId('catalog-detail-surface-tile');
    expect(tiles).toHaveLength(4);
    // Channels was never captured — an em dash and "Not captured", not a zero.
    expect(tiles[3]).toHaveTextContent('Not captured');
    expect(tiles[2]).toHaveTextContent('27');

    const bar = screen.getByTestId('catalog-detail-surface-bar');
    expect(bar.querySelectorAll('.cid-compbar__slice')).toHaveLength(3);
  });

  it('says so plainly when nothing was captured', async () => {
    await renderDetail({
      ...ITEM,
      summary: { services: null, operations: null, types: null, channels: null },
      parsed: [],
    });
    expect(screen.getByTestId('catalog-detail-summary')).toHaveTextContent(/not been captured/i);
    expect(screen.queryByTestId('catalog-detail-surface-bar')).not.toBeInTheDocument();
  });

  it('does not say "not captured" above a parsed model it is already listing (#7128)', async () => {
    await renderDetail({
      ...ITEM,
      summary: { services: null, operations: null, types: null, channels: null },
    });
    expect(screen.getByTestId('catalog-detail-summary')).not.toHaveTextContent(/not been captured/i);
    expect(screen.getAllByTestId('catalog-detail-parsed-entity').length).toBeGreaterThan(0);
  });

  it('prints the quality band in the grade vocabulary beside the captured letter', async () => {
    await renderDetail();
    const snapshot = screen.getByTestId('catalog-detail-quality-snapshot');
    expect(snapshot).toHaveTextContent('84');
    expect(snapshot).toHaveTextContent('Good · 70–89');
    expect(snapshot).toHaveTextContent('Minor improvements needed.');
    expect(snapshot.querySelector('[data-testid="grade-chip"]')).toHaveTextContent('B');
  });

  it('states what was captured about the source, and what it means', async () => {
    await renderDetail();
    const snapshot = screen.getByTestId('catalog-detail-source-snapshot');
    expect(snapshot).toHaveTextContent('claims-837p-sample.edi');
    expect(snapshot).toHaveTextContent('File upload');
    expect(snapshot).toHaveTextContent('Content captured');
    expect(snapshot).toHaveTextContent('Downloadable');
  });

  it('reports "Reference only" rather than dropping the chip when no bytes were kept', async () => {
    await renderDetail({
      ...ITEM,
      source: { ...ITEM.source, hasContent: false, downloadable: false },
    });
    expect(screen.getByTestId('catalog-detail-source-snapshot')).toHaveTextContent(
      'Reference only',
    );
  });

  it('renders the parsed model as one card per group with its entity rows', async () => {
    await renderDetail();
    const group = screen.getByTestId('catalog-detail-parsed-group');
    expect(group).toHaveTextContent('Types');
    expect(within(group).getAllByTestId('catalog-detail-parsed-entity')).toHaveLength(2);
  });
});

describe('categories (MFI-6.3)', () => {
  it('shows the domain and tags in the header, and opens the Categorize dialog', async () => {
    await renderDetail({ ...ITEM, paradigm: 'data_schema', domain: 'healthcare', tags: ['claims', 'x12'] });
    const line = screen.getByTestId('catalog-card-categories');
    expect(line).toHaveTextContent('claims');
    const button = screen.getByTestId('catalog-detail-categorize');
    expect(button).toHaveTextContent('Edit categories');
    fireEvent.click(button);
    const dialog = await screen.findByTestId('catalog-categories-dialog');
    expect(dialog).toHaveTextContent('Categorize Claims 837P');
    expect(within(dialog).getByTestId('catalog-categories-paradigm')).toHaveTextContent('data_schema');
  });

  it('offers "Categorize…" on an uncategorized item, and nothing on a deleted one', async () => {
    const { unmount } = await renderDetail({ ...ITEM, domain: null, tags: [] });
    expect(screen.getByTestId('catalog-detail-categorize')).toHaveTextContent('Categorize…');
    expect(screen.queryByTestId('catalog-card-categories')).not.toBeInTheDocument();
    unmount();
    await renderDetail({ ...ITEM, deleted_at: '2026-08-16T00:00:00.000Z' });
    expect(screen.queryByTestId('catalog-detail-categorize')).not.toBeInTheDocument();
  });
});

describe('the Provenance pane', () => {
  it('draws the four steps with their fixed titles, in order', async () => {
    mockSearch = 'tab=provenance';
    await renderDetail();
    const rail = screen.getByTestId('catalog-detail-provenance');
    for (const [testId, title] of [
      ['catalog-detail-stage-intake', 'Source intake'],
      ['catalog-detail-stage-detection', 'Format detection'],
      ['catalog-detail-stage-normalization', 'Normalization'],
      ['catalog-detail-stage-record', 'API Library record'],
    ] as const) {
      expect(within(rail).getByTestId(testId)).toHaveTextContent(title);
    }
    expect(rail).toHaveTextContent('x12-adapter 1.4.0');
    expect(rail).toHaveTextContent('job_2c9f4a71');
    expect(rail).toHaveTextContent('Ada Lovelace');
  });

  it('shows the connector, remote API and remote revision of a connector-synced item (CDG-1.1)', async () => {
    mockSearch = 'tab=provenance';
    await renderDetail({
      ...ITEM,
      formatMetadata: { ...ITEM.formatMetadata, inputKind: 'connector', sourceLabel: 'orders.json' },
      source: {
        kind: 'connector',
        label: 'orders.json',
        uri: null,
        hasContent: true,
        downloadable: true,
        connector: {
          connectorId: 'c0ffee00-0000-4000-8000-000000000001',
          connectorKind: 'kong-konnect',
          connectorName: 'Prod gateway',
          remoteId: 'svc-42',
          remoteName: 'Orders',
          remoteRevision: 'r7',
        },
      },
    });
    const intake = screen.getByTestId('catalog-detail-stage-intake');
    expect(intake).toHaveTextContent('Synced by an API source');
    const block = within(intake).getByTestId('catalog-detail-connector-source');
    expect(block).toHaveTextContent('API sourceProd gateway (kong-konnect)');
    expect(block).toHaveTextContent('Remote APIOrders · svc-42');
    expect(block).toHaveTextContent('Remote revisionr7');
  });

  it('draws no connector block for an uploaded item', async () => {
    mockSearch = 'tab=provenance';
    await renderDetail();
    expect(screen.queryByTestId('catalog-detail-connector-source')).not.toBeInTheDocument();
  });

  it('says which facts were never recorded rather than leaving the step blank', async () => {
    mockSearch = 'tab=provenance';
    await renderDetail({ ...ITEM, sourceFormat: null, protocol: null, toolVersions: null });
    const rail = screen.getByTestId('catalog-detail-provenance');
    expect(rail).toHaveTextContent('No detected format or protocol was recorded.');
    expect(rail).toHaveTextContent('Tool versions were not recorded for this import.');
  });

  it('splits into Source & provenance and Toolchain & routing (MFI-25.8)', async () => {
    mockSearch = 'tab=provenance';
    await renderDetail();
    const card = screen.getByTestId('catalog-detail-provenance');
    expect(
      within(card).getByRole('heading', { level: 4, name: 'Source & provenance' })
    ).toBeInTheDocument();
    const routing = within(card).getByRole('region', { name: 'Toolchain & routing' });
    expect(routing).toBe(screen.getByTestId('catalog-detail-routing'));
    // The rail keeps the tool-version chips and the import-job id.
    const source = within(card).getByRole('region', { name: 'Source & provenance' });
    expect(source).toHaveTextContent('x12-adapter 1.4.0');
    expect(source).toHaveTextContent('job_2c9f4a71');
  });

  it('renders the fingerprint, Publishable: false and the recorded routing note', async () => {
    mockSearch = 'tab=provenance';
    await renderDetail();
    const fingerprint = screen.getByTestId('catalog-detail-fingerprint');
    // First and last eight characters; the whole value is the tooltip.
    expect(fingerprint).toHaveTextContent('sha256:9…9e85c2e0');
    expect(within(fingerprint).getByTitle('sha256:9a41f07be2d35c18a6e0b4f7d2c19e85c2e0')).toBeInTheDocument();
    expect(screen.getByTestId('catalog-detail-publishable')).toHaveTextContent(
      'falseConvert it to an OpenAPI Project to publish it.'
    );
    const note = screen.getByTestId('catalog-detail-routing-note');
    expect(note).toHaveTextContent('x12 is OpenAPI-worthy but not OpenAPI');
    expect(note).not.toHaveTextContent('Derived from the format');
  });

  it('derives the routing note from the format, and says so, when none was recorded', async () => {
    mockSearch = 'tab=provenance';
    await renderDetail({
      ...ITEM,
      formatMetadata: { sourceLabel: 'claims-837p-sample.edi', inputKind: 'file' },
    });
    expect(screen.getByTestId('catalog-detail-fingerprint')).toHaveTextContent('Not recorded');
    const note = screen.getByTestId('catalog-detail-routing-note');
    expect(note).toHaveTextContent(
      'is not OpenAPI, so the import stored it as a library item rather than a Project.'
    );
    expect(note).toHaveTextContent('Derived from the format; the import did not record a reason.');
  });
});

describe('the converted strip', () => {
  it('names the conversion, its version and its live target', async () => {
    await renderDetail();
    const strip = screen.getByTestId('catalog-detail-converted');
    expect(strip).toHaveTextContent('Re-converted to OpenAPI project');
    expect(strip).toHaveTextContent('ver_5c0d21');
    expect(within(strip).getByRole('link', { name: 'Claims 837P (OpenAPI)' })).toBeInTheDocument();
  });

  it('strikes a deleted target through instead of offering a dead link', async () => {
    await renderDetail({
      ...ITEM,
      conversion: { ...ITEM.conversion, projectDeleted: true },
    });
    const strip = screen.getByTestId('catalog-detail-converted');
    expect(within(strip).queryByRole('link')).not.toBeInTheDocument();
    const dead = strip.querySelector('.cid-converted__deleted')!;
    expect(dead).toHaveTextContent('Claims 837P (OpenAPI)');
    expect(dead).toHaveAttribute('title', 'The converted project was deleted');
  });

  it('draws nothing at all for an item that was never converted', async () => {
    await renderDetail({ ...ITEM, conversion: null });
    expect(screen.queryByTestId('catalog-detail-converted')).not.toBeInTheDocument();
  });

  it('follows "View conversion history" to the Conversions pane', async () => {
    await renderDetail();
    fireEvent.click(screen.getByTestId('catalog-detail-converted-history-link'));
    expect(screen.getByTestId('catalog-detail-tab-conversions')).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });
});

describe('a deleted item', () => {
  const DELETED = { ...ITEM, deleted_at: '2026-08-16T10:00:00.000Z' };

  it('hides the two verbs that would write, and keeps the one that reads', async () => {
    await renderDetail(DELETED);
    expect(screen.queryByTestId('catalog-detail-convert')).not.toBeInTheDocument();
    expect(screen.queryByTestId('catalog-detail-export')).not.toBeInTheDocument();
    expect(screen.getByTestId('catalog-detail-view-code')).toBeInTheDocument();
  });

  it('says Deleted in the header badge', async () => {
    await renderDetail(DELETED);
    expect(screen.getByTestId('catalog-detail-status')).toHaveTextContent('Deleted');
  });
});

describe('the states', () => {
  it('holds the reader with a live region while the item loads', () => {
    mockReads(ITEM);
    render(<CatalogItemDetailClient itemId={ITEM.id} />);
    expect(screen.getByText('Loading library item…')).toBeInTheDocument();
  });

  it('draws the header, tab strip and Overview as skeletons while loading (MFI-28.6)', () => {
    mockReads(ITEM);
    const { container } = render(<CatalogItemDetailClient itemId={ITEM.id} />);
    expect(screen.getByTestId('catalog-detail-loading')).toHaveAttribute('role', 'status');
    expect(container.querySelector('.page-header')).not.toBeNull();
    expect(container.querySelector('.cid-tabs')).not.toBeNull();
    expect(container.querySelectorAll('.cid-tile').length).toBeGreaterThan(0);
    expect(container.querySelector('[class*="animate-spin"]')).toBeNull();
  });

  it('offers a retry and a way back when the item cannot be read', async () => {
    mockReads(null, false);
    render(<CatalogItemDetailClient itemId={ITEM.id} />);
    const error = await screen.findByTestId('catalog-detail-error');
    expect(error).toHaveTextContent(/not found/i);
    fireEvent.click(within(error).getByRole('button', { name: 'Back to API Library' }));
    expect(mockPush).toHaveBeenCalledWith('/ade/dashboard/api-library');
  });

  it('never offers Publish — a catalog item is the non-publishable slice of projects', async () => {
    await renderDetail();
    // No *control* to publish. The Provenance tab does state the flag in words — its
    // "Publishable: false" row (MFI-25.8) — so the invariant is on roles, not on text.
    for (const role of ['button', 'link', 'menuitem'] as const) {
      expect(screen.queryByRole(role, { name: /publish/i })).not.toBeInTheDocument();
    }
  });
});

/**
 * `e2e/hive-catalog-item.spec.ts` measures this screen in a real browser — no horizontal
 * document scroll across the nine themes, both densities and all six font scales, and axe —
 * against markup the components actually render. That markup is written here, from the very
 * renders this suite pins, into `e2e/fixtures/hive-catalog-item/` when
 * `CATALOG_ITEM_FIXTURE_DUMP=1` is set:
 *
 *     CATALOG_ITEM_FIXTURE_DUMP=1 npx jest -c jest.config.ts \
 *       tests/catalog-item-detail-hive.test.tsx -t fixtures
 *
 * Without the variable the test still runs — it renders every surface and checks each is there
 * — so a change to a component that would leave the fixtures stale fails loudly here before it
 * fails quietly in the browser.
 */
describe('the browser fixtures', () => {
  // The docs draw the released page, read from the release gate alone: no preview override.
  // The shell would also have loaded the format maturities (FMT-2, #8018), so the X12 item's
  // header carries its Beta badge.
  beforeAll(() => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    setFormatMaturityRows(FIXTURE_FORMAT_MATURITY);
  });
  afterAll(() => {
    process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'dependency-graph,schema-registry';
    resetFormatMaturity();
  });

  const OUT = path.join(__dirname, '..', 'e2e', 'fixtures', 'hive-catalog-item');
  const dump = process.env.CATALOG_ITEM_FIXTURE_DUMP === '1';

  /** Write one fixture, or just assert it could be. */
  const write = (name: string, html: string) => {
    expect(html.length).toBeGreaterThan(0);
    if (!dump) return;
    fs.mkdirSync(OUT, { recursive: true });
    fs.writeFileSync(path.join(OUT, `${name}.html`), html);
  };

  /** The page column the shell would put this screen in. */
  const page = () => document.querySelector('.page') as HTMLElement;

  it('renders every surface the browser spec mounts (and writes the fixtures on request)', async () => {
    await renderDetail();

    // Overview — the pane a reader lands on, and the widest grid on the screen.
    // X12 is a beta format: the header's format pill carries the Beta badge (FMT-2, #8018).
    expect(
      page().querySelector('.cid-meta [data-testid="format-maturity-badge"]'),
    ).not.toBeNull();
    write('overview', page().outerHTML);

    // Provenance — the four-step rail, whose connector is the thing the browser measures.
    fireEvent.click(screen.getByTestId('catalog-detail-tab-provenance'));
    await waitFor(() => expect(screen.getByTestId('catalog-detail-pane-provenance')).toBeVisible());
    write('provenance', page().outerHTML);

  });

  /**
   * The documentation site's catalog item page (`apiome-docs/screens.json`, DOCS-1.6) shows every
   * tab. The ones no browser spec mounts are written here.
   */
  it('renders the remaining tabs for the docs fixtures', async () => {
    await renderDetail();
    // The Source & code and Lint panes read the raw payload as text; serve the X12 837 sample the
    // repository ships, and give every other response a `text()` too.
    const reads = global.fetch as unknown as (input: unknown) => Promise<Response>;
    const sample = fs.readFileSync(
      path.join(__dirname, '..', 'examples', 'edi-x12', '07-837-composite-claim.edi'),
      'utf8',
    );
    global.fetch = jest.fn(async (input: unknown) => {
      if (String(input).endsWith('/source')) {
        return { ok: true, status: 200, text: async () => sample } as Response;
      }
      const response = await reads(input);
      return { ...response, text: async () => JSON.stringify(await response.json()) } as Response;
    }) as unknown as typeof fetch;
    for (const tab of ['source', 'conversions', 'lint', 'test-bench', 'versions']) {
      fireEvent.click(screen.getByTestId(`catalog-detail-tab-${tab}`));
      await waitFor(() => expect(screen.getByTestId(`catalog-detail-pane-${tab}`)).toBeVisible());
      // Let the pane's own load settle before it is written.
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 50));
      });
      write(`tab-${tab}`, page().outerHTML);
    }
  });

  /**
   * FMT-8.6 (#5467): the Overview of an item Apiome inferred — a Postman collection, whose
   * operations the shared engine inferred from its saved requests (MFI-32.7) and whose schemas were
   * read from example bodies. The docs page on inference
   * provenance (`apiome-docs` screenshot `catalog-item-inference-provenance`) shows its badges and
   * the Provenance filter.
   */
  it('writes the Overview of an inferred source, with its provenance badges and filter', async () => {
    mockReads({
      ...ITEM,
      name: 'Orders API',
      slug: 'orders-api',
      description: 'Orders service collection exported from Postman (Collection v2.1).',
      sourceFormat: 'postman',
      protocol: 'http',
      formatMetadata: {
        ...ITEM.formatMetadata,
        sourceLabel: 'orders.postman_collection.json',
        routingReason: 'postman is OpenAPI-worthy but not OpenAPI (3 operation(s), 2 type(s), 0 channel(s)) → library item.',
      },
      toolVersions: { 'postman-adapter': '2.1.0' },
      paradigm: 'rest',
      domain: 'commerce',
      tags: ['orders', 'postman'],
      summary: { services: 1, operations: 3, types: 2, channels: null },
      source: { ...ITEM.source, label: 'orders.postman_collection.json', uri: 'upload://orders.postman_collection.json' },
      conversion: null,
      provenanceSummary: { declared: 0, inferred: 11, synthesized: 1, total: 12, inferredRatio: 0.9167 },
      parsed: [
        {
          title: 'Operations',
          subtitle: 'callable operations',
          entities: [
            {
              name: 'Create order',
              tag: 'POST',
              meta: '/orders',
              fields: [],
              provenance: 'inferred',
              provenanceEvidence: null,
            },
            {
              name: 'Get order',
              tag: 'GET',
              meta: '/orders/{orderId}',
              fields: [],
              provenance: 'inferred',
              provenanceEvidence: null,
            },
            {
              name: 'List orders',
              tag: 'GET',
              meta: '/orders',
              fields: [],
              provenance: 'inferred',
              provenanceEvidence: null,
            },
          ],
        },
        {
          title: 'Types',
          subtitle: 'named types',
          entities: [
            {
              name: 'PostOrderRequest',
              tag: 'OBJECT',
              meta: null,
              fields: [],
              provenance: 'inferred',
              provenanceEvidence: 'Schema inferred from the example request body of POST /orders.',
            },
            {
              name: 'PostOrderRequest_lines_item',
              tag: 'OBJECT',
              meta: null,
              fields: [],
              provenance: 'synthesized',
              provenanceEvidence: 'Named by Apiome after the place it is written: PostOrderRequest.lines.',
            },
          ],
        },
      ],
    });
    render(<CatalogItemDetailClient itemId={ITEM.id} />);
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 1, name: /Orders API/ })).toBeInTheDocument(),
    );
    expect(screen.getByTestId('catalog-detail-provenance-filter')).toBeInTheDocument();
    expect(screen.getAllByTestId('catalog-detail-parsed-provenance')).toHaveLength(5);
    write('overview-provenance', page().outerHTML);
  });

  /**
   * MFI-32.5 (#4407): the Provenance tab of a HAR capture, whose import redacted credentials. The
   * docs page on secrets in collections (screenshot `catalog-item-provenance-secret-scrub`) shows the
   * **Secret scrub** row: the count, the types and the redaction sites — never a value.
   */
  it('writes the Provenance of a scrubbed capture, with its redaction sites', async () => {
    mockReads({
      ...ITEM,
      name: 'Dashboard API',
      slug: 'dashboard-api',
      description: 'Traffic recorded from the dashboard in Chrome devtools.',
      sourceFormat: 'har',
      protocol: 'http',
      paradigm: 'rest',
      domain: 'internal',
      tags: ['dashboard', 'har'],
      formatMetadata: {
        ...ITEM.formatMetadata,
        sourceLabel: 'dashboard.har',
        routingReason: 'har is OpenAPI-worthy but not OpenAPI (6 operation(s), 4 type(s), 0 channel(s)) → library item.',
        secretScrub: {
          scrubbed: true,
          redactions: 5,
          secret_types: ['authorization-header', 'cookie-header', 'cookie-jar-value'],
          findings: [
            { secret_type: 'authorization-header', line: 18, occurrences: 1 },
            { secret_type: 'cookie-header', line: 22, occurrences: 1 },
            { secret_type: 'cookie-jar-value', line: 31, occurrences: 2 },
            { secret_type: 'authorization-header', line: 74, occurrences: 1 },
          ],
          applied: true,
          source_withheld: false,
          mode: 'enforce',
          policy_tier: 'format_locked',
        },
      },
      toolVersions: { 'har-adapter': '1.0.0' },
      source: { ...ITEM.source, label: 'dashboard.har', uri: 'upload://dashboard.har' },
      conversion: null,
    });
    render(<CatalogItemDetailClient itemId={ITEM.id} />);
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 1, name: /Dashboard API/ })).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId('catalog-detail-tab-provenance'));
    await waitFor(() => expect(screen.getByTestId('catalog-detail-pane-provenance')).toBeVisible());
    const row = screen.getByTestId('catalog-detail-secret-scrub');
    expect(row).toHaveTextContent('5 redacted');
    expect(row).toHaveTextContent('Always enforced for this format.');
    const sites = screen.getByTestId('catalog-detail-secret-scrub-sites');
    expect(sites.children).toHaveLength(4);
    // The docs screenshot shows the sites expanded.
    (sites.closest('details') as HTMLDetailsElement).open = true;
    write('provenance-secret-scrub', page().outerHTML);
  });

  /**
   * MFI-31.1 (#4398): the Provenance tab of a GraphQL item that is re-checked daily against its
   * live endpoint, and the dialog that sets it up. The docs page on keeping an item fresh
   * (screenshots `catalog-item-refresh` and `catalog-item-refresh-dialog`) shows both.
   */
  it('writes the Live refresh card and its dialog (MFI-31.1)', async () => {
    mockReads(
      {
        ...ITEM,
        name: 'Countries GraphQL',
        slug: 'countries-graphql',
        description: 'The public countries API, introspected from its live endpoint.',
        sourceFormat: 'graphql',
        protocol: 'graphql',
        paradigm: 'graph',
        formatMetadata: {
          ...ITEM.formatMetadata,
          sourceLabel: 'countries.graphql',
          inputKind: 'url',
          routingReason: 'graphql is OpenAPI-worthy but not OpenAPI (3 operation(s), 9 type(s), 0 channel(s)) → library item.',
        },
        toolVersions: { graphql: '16.9.0' },
        source: { ...ITEM.source, kind: 'url', label: 'countries.graphql', uri: 'https://countries.example.com/graphql' },
        conversion: null,
      },
      true,
      {
        ...REFRESH_OFF,
        configured: true,
        cadence: 'daily',
        adapter: 'graphql',
        endpoint: 'https://countries.example.com/graphql',
        authType: 'bearer',
        hasCredential: true,
        status: 'changed',
        lastCheckedAt: '2026-10-27T06:00:00.000Z',
        lastSuccessAt: '2026-10-27T06:00:00.000Z',
        lastFingerprint: 'sha256:4be1c2d9e07a',
        nextCheckAt: '2026-10-28T06:00:00.000Z',
      },
    );
    render(<CatalogItemDetailClient itemId={ITEM.id} />);
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 1, name: /Countries GraphQL/ })).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTestId('catalog-detail-tab-provenance'));
    await waitFor(() =>
      expect(screen.getByTestId('catalog-detail-refresh-status')).toHaveTextContent('Source changed'),
    );
    expect(screen.getByTestId('catalog-detail-refresh-facts')).toHaveTextContent('Stored (encrypted)');
    write('provenance-refresh', page().outerHTML);

    fireEvent.click(screen.getByTestId('catalog-detail-refresh-edit'));
    const dialog = await screen.findByTestId('catalog-refresh-dialog');
    expect(within(dialog).getByTestId('catalog-refresh-auth')).toHaveTextContent('Keep current credential');
    write('refresh-dialog', page().outerHTML + (dialog.parentElement as HTMLElement).outerHTML);
  });

  /**
   * MFI-31.3 (#4400): an item a scheduled live refresh found drifted — the banner above the panes,
   * then "What changed" on the Versions pane it opens (docs screenshots `catalog-item-drift-banner`
   * and `catalog-item-drift-changes`). No conversion, so the banner is the page's one banner.
   */
  it('writes the drift banner and the What changed panel (MFI-31.3)', async () => {
    const eventId = 'd1f7e000-0000-4000-8000-000000000002';
    const drift = {
      eventId,
      severity: 'breaking',
      versionId: 'ver_9a1f00',
      versionLabel: '2026-10-28T06:00Z',
      changeCount: 3,
      counts: { safe: 2, dangerous: 0, breaking: 1 },
      trigger: 'sweep',
      detectedAt: '2026-10-28T06:00:00Z',
      link: `/ade/dashboard/api-library/${ITEM.id}?tab=versions&drift=${eventId}`,
    };
    await renderDetail({ ...ITEM, conversion: null, drift });
    const banner = await screen.findByTestId('catalog-drift-banner');
    expect(banner).toHaveTextContent('Live refresh found breaking changes in version 2026-10-28T06:00Z');
    write('drift-banner', page().outerHTML);

    const reads = global.fetch as unknown as (input: unknown) => Promise<Response>;
    global.fetch = jest.fn(async (input: unknown) => {
      if (String(input) === `/api/catalog/${encodeURIComponent(ITEM.id)}/drift`) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            events: [
              {
                ...drift,
                parentVersionId: 'ver_5c0d21',
                parentVersionLabel: '1.4.0',
                notification: 'sent',
                notifiedAt: '2026-10-28T06:00:00Z',
                dismissedAt: null,
                changes: [
                  {
                    severity: 'breaking',
                    category: 'field',
                    kind: 'removed',
                    key: 'Claim.patientId',
                    ruleId: 'removed-entity',
                    rationale: "field 'Claim.patientId' was removed; callers that depend on it break",
                  },
                  {
                    severity: 'safe',
                    category: 'operation',
                    kind: 'added',
                    key: 'Query.claimsByProvider',
                    ruleId: 'added-entity',
                    rationale: "operation 'Query.claimsByProvider' was added; existing callers are unaffected",
                  },
                  {
                    severity: 'safe',
                    category: 'field',
                    kind: 'added',
                    key: 'Claim.submittedAt',
                    ruleId: 'added-entity',
                    rationale: "field 'Claim.submittedAt' was added; existing callers are unaffected",
                  },
                ],
              },
            ],
          }),
        } as Response;
      }
      return reads(input);
    }) as unknown as typeof fetch;
    fireEvent.click(screen.getByTestId('catalog-drift-open'));
    await waitFor(() => expect(screen.getByTestId('catalog-detail-pane-versions')).toBeVisible());
    await screen.findByTestId('catalog-drift-changes');
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    write('tab-versions-drift', page().outerHTML);
  });

  /**
   * RAR-6.2 (#3539): an X12 item uploaded 151 days ago — the stale banner above the panes, the
   * Uploaded file card on Provenance and the re-upload dialog (docs screenshots
   * `catalog-item-stale-upload`, `catalog-item-upload` and `catalog-item-reupload-dialog`). No
   * conversion, so the banner is the page's one banner.
   */
  it('writes the stale upload banner, the Uploaded file card and the re-upload dialog (RAR-6.2)', async () => {
    mockReadsWithUpload({ ...ITEM, conversion: null }, STALE_UPLOAD);
    render(<CatalogItemDetailClient itemId={ITEM.id} />);
    await screen.findByTestId('catalog-stale-upload-banner');
    write('stale-upload-banner', page().outerHTML);

    fireEvent.click(screen.getByTestId('catalog-detail-tab-provenance'));
    await waitFor(() => expect(screen.getByTestId('catalog-detail-pane-provenance')).toBeVisible());
    expect(screen.getByTestId('catalog-detail-upload-status')).toHaveTextContent('May be stale');
    await screen.findByTestId('catalog-detail-refresh-facts');
    write('provenance-upload', page().outerHTML);

    fireEvent.click(screen.getByTestId('catalog-detail-upload-reupload'));
    const dialog = await screen.findByTestId('catalog-reupload-dialog');
    write('reupload-dialog', page().outerHTML + (dialog.parentElement as HTMLElement).outerHTML);
  });

  it('writes the deleted surface, whose header has lost its two writing verbs', async () => {
    await renderDetail({
      ...ITEM,
      deleted_at: '2026-08-16T10:00:00.000Z',
      conversion: { ...ITEM.conversion, projectDeleted: true },
    });
    write('deleted', page().outerHTML);
  });

  it('writes the read-only surface of an item whose format is no longer supported (#8015)', async () => {
    await renderDetail({
      ...ITEM,
      description: 'A claim record layout, imported from a COBOL copybook before the format was removed.',
      sourceFormat: 'cobolcopybook',
      formatSupported: false,
      formatMetadata: { ...ITEM.formatMetadata, sourceLabel: 'claims-837p.cpy' },
      conversion: null,
      tags: ['claims'],
    });
    expect(await screen.findByTestId('catalog-format-unsupported')).toHaveTextContent(
      'Format no longer supported',
    );
    write('format-unsupported', page().outerHTML);
  });

  /**
   * The two format inspectors, which the ticket's *first* acceptance criterion is about:
   * "Both inspectors render their hierarchies without horizontal page scroll."
   *
   * They are written from the Format details pane rather than from the whole screen because
   * the pane fetches its analysis record lazily — the record has to be mocked, and mocking it
   * through the screen would mean mocking the item read twice over. What the browser measures
   * is the pane in the page column it is drawn in, which is the width that matters.
   */
  describe('the format inspectors', () => {
    /** Route the two GETs the Format details pane makes. */
    const mockAnalysis = (record: AnalysisRecord) => {
      global.fetch = jest.fn(async (input: unknown) => {
        const url = String(input);
        if (url.includes('/format-capabilities')) {
          return {
            ok: true,
            status: 200,
            json: async () => ({ success: true, ...REGISTRY_SNAPSHOT }),
          };
        }
        if (url.includes('/analysis')) {
          return { ok: true, status: 200, json: async () => ({ success: true, record }) };
        }
        throw new Error(`unexpected fetch: ${url}`);
      }) as unknown as typeof fetch;
    };

    /** Mount the pane inside the page column the shell would draw it in. */
    const renderPane = async (record: AnalysisRecord, sourceFormat: string) => {
      resetFormatCapabilitiesCache();
      mockAnalysis(record);
      const { container } = render(
        <div className="page">
          <div className="page-body">
            <div className="cid-pane">
              <CatalogFormatDetailPanel
                itemId={ITEM.id}
                summary={{ ...AVAILABLE_SUMMARY, nodeCount: record.analysis.metrics.nodeCount }}
                sourceFormat={sourceFormat}
                active
                sourceAvailable
                onViewSourceLine={() => {}}
                nodeHref={(nodeId) => `/ade/dashboard/api-library/${ITEM.id}?tab=format&node=${nodeId}`}
              />
            </div>
          </div>
        </div>,
      );
      await waitFor(() => expect(screen.getByRole('tree')).toBeInTheDocument());
      return container;
    };

    it('writes the X12 interchange inspector', async () => {
      const container = await renderPane(x12ScannedRecord(), 'edix12');
      expect(screen.getByTestId('catalog-x12-inspector')).toBeInTheDocument();
      write('inspector-x12', (container.firstElementChild as HTMLElement).outerHTML);
    });
  });
});

describe('the stale upload hint (RAR-6.2)', () => {
  it('flags a stale upload above the panes and opens its details on Provenance', async () => {
    mockReadsWithUpload(ITEM, STALE_UPLOAD);
    render(<CatalogItemDetailClient itemId={ITEM.id} />);
    const banner = await screen.findByTestId('catalog-stale-upload-banner');
    expect(banner).toHaveTextContent('claims-837p-sample.edi was uploaded 151 days ago');
    expect(within(banner).getByTestId('catalog-stale-upload-reupload')).toBeInTheDocument();

    fireEvent.click(within(banner).getByTestId('catalog-stale-upload-details'));
    await waitFor(() => expect(screen.getByTestId('catalog-detail-pane-provenance')).toBeVisible());
    expect(screen.getByTestId('catalog-detail-upload-status')).toHaveTextContent('May be stale');
    expect(screen.getByTestId('catalog-detail-upload-settings')).toHaveTextContent('Class names: camelCase');
  });

  it('opens the re-upload dialog from the banner', async () => {
    mockReadsWithUpload(ITEM, STALE_UPLOAD);
    render(<CatalogItemDetailClient itemId={ITEM.id} />);
    fireEvent.click(await screen.findByTestId('catalog-stale-upload-reupload'));
    expect(await screen.findByTestId('catalog-reupload-dialog')).toHaveTextContent('Re-upload Claims 837P');
  });

  it('shows no hint for a recent upload or an item that is not an upload', async () => {
    const quiet = [
      { ...STALE_UPLOAD, stale: false, ageDays: 3 },
      { ...STALE_UPLOAD, eligible: false, stale: false },
    ];
    for (const upload of quiet) {
      mockReadsWithUpload(ITEM, upload);
      const view = render(<CatalogItemDetailClient itemId={ITEM.id} />);
      await screen.findByRole('heading', { level: 1, name: /Claims 837P/ });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
      expect(screen.queryByTestId('catalog-stale-upload-banner')).not.toBeInTheDocument();
      view.unmount();
    }
  });
});
