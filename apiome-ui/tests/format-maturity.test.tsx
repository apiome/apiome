/**
 * Format maturity in the UI (FMT-2, #8018).
 *
 * Covers the ticket's acceptance criteria where they live:
 *  - the pure lookup (`utils/format-maturity.ts`): a beta format is beta under every token the UI
 *    holds for it (import key, export target key, version key, catalog alias), a stable one is
 *    stable, and an unknown one is unknown — never guessed as beta;
 *  - the store: one fetch, a failure leaves no badges;
 *  - the Beta badge on the shared format pill (catalog rows, detail header, pickers), on the
 *    export target grid (export dialog and Export Studio), in the import wizard's detected-format
 *    tile and in the catalog format facet — and **no badge on a stable format**;
 *  - the result notice and its docs link;
 *  - the **Stable formats only** filter on the export grid and the format facet;
 *  - the badge's colours come from theme tokens, so it holds in light and dark.
 */

import fs from 'node:fs';
import path from 'node:path';

import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { jest } from '@jest/globals';

import {
  BETA_RESULT_NOTICE,
  FORMAT_MATURITY_DOCS_HREF,
  buildFormatMaturityIndex,
  filterStableFormats,
  isBetaFormat,
  maturityForFormat,
  parseFormatMaturity,
  slimFormatMaturityRows,
  type FormatMaturityRow,
} from '../src/app/utils/format-maturity';
import {
  getFormatMaturityIndex,
  loadFormatMaturity,
  resetFormatMaturity,
  setFormatMaturityRows,
} from '../src/app/components/ui/formatMaturityStore';
import {
  BetaFormatNotice,
  FormatMaturityBadge,
} from '../src/app/components/ui/FormatMaturityBadge';
import { FormatPill } from '../src/app/components/ui/catalog/FormatPill';
import { ExportTargetGrid } from '../src/app/components/ade/dashboard/export/ExportTargetGrid';
import {
  exportTargetCards,
  type ExportTargetsResponse,
} from '../src/app/components/ade/dashboard/export/exportTargetCatalog';
import { CatalogFormatFacet } from '../src/app/components/ade/catalog';
import { SpecMetaTiles } from '../src/app/components/ade/import/SpecMetaTiles';

/** A slice of `GET /v1/formats/matrix` with the FMT-1 maturities. */
const ROWS: FormatMatrixRowFixture[] = [
  {
    key: 'openapi',
    maturity: 'stable',
    version_coverage: ['openapi-3.0', 'openapi-3.1', 'swagger-2.0'],
    export_support: { target_key: 'openapi' },
  },
  { key: 'grpc', maturity: 'stable', version_coverage: ['protobuf'], export_support: { target_key: 'proto' } },
  { key: 'graphql', maturity: 'stable', version_coverage: ['graphql'], export_support: { target_key: 'graphql' } },
  { key: 'raml', maturity: 'beta', version_coverage: ['raml-1.0'], export_support: { target_key: 'raml' } },
  { key: 'wsdl', maturity: 'beta', version_coverage: [], export_support: { target_key: null } },
  { key: 'avro', maturity: 'beta', version_coverage: ['avro-1.12'], export_support: { target_key: 'avro' } },
];
type FormatMatrixRowFixture = FormatMaturityRow;

const INDEX = buildFormatMaturityIndex(ROWS);

afterEach(() => {
  resetFormatMaturity();
});

describe('format-maturity lookup', () => {
  it('parses only the two declared maturities', () => {
    expect(parseFormatMaturity('stable')).toBe('stable');
    expect(parseFormatMaturity(' BETA ')).toBe('beta');
    expect(parseFormatMaturity('ready')).toBeNull();
    expect(parseFormatMaturity(undefined)).toBeNull();
    expect(parseFormatMaturity(3)).toBeNull();
  });

  it('finds a format by import key, export target key, version key and catalog alias', () => {
    expect(maturityForFormat(INDEX, 'raml')).toBe('beta');
    expect(maturityForFormat(INDEX, 'RAML-1.0')).toBe('beta');
    expect(maturityForFormat(INDEX, 'openapi-3.1')).toBe('stable');
    expect(maturityForFormat(INDEX, 'proto')).toBe('stable');
    // A catalog item stores gRPC as `protobuf`; the catalog routes it to the `grpc` adapter.
    expect(maturityForFormat(INDEX, 'protobuf')).toBe('stable');
  });

  it('treats an unnamed, empty or absent format as unknown, not beta', () => {
    expect(maturityForFormat(INDEX, 'nothing-like-this')).toBeNull();
    expect(maturityForFormat(INDEX, '')).toBeNull();
    expect(maturityForFormat(INDEX, null)).toBeNull();
    expect(maturityForFormat(new Map(), 'raml')).toBeNull();
    expect(isBetaFormat(INDEX, 'nothing-like-this')).toBe(false);
  });

  it('ignores rows without a recognised maturity (REST builds older than FMT-1)', () => {
    const index = buildFormatMaturityIndex([{ key: 'raml' }, { key: 'wsdl', maturity: 'ready' }]);
    expect(index.size).toBe(0);
  });

  it('keeps the first row when two rows claim the same token', () => {
    const index = buildFormatMaturityIndex([
      { key: 'a', maturity: 'stable', version_coverage: ['shared'] },
      { key: 'b', maturity: 'beta', version_coverage: ['shared'] },
    ]);
    expect(index.get('shared')).toBe('stable');
  });

  it('filters beta options only when "Stable formats only" is on, keeping unknown ones', () => {
    const items = ['openapi', 'raml', 'mystery'];
    expect(filterStableFormats(items, (x) => x, INDEX, false)).toEqual(items);
    expect(filterStableFormats(items, (x) => x, INDEX, true)).toEqual(['openapi', 'mystery']);
  });

  it('slims untrusted matrix rows to the fields it reads', () => {
    const slim = slimFormatMaturityRows([
      {
        key: 'raml',
        maturity: 'beta',
        label: 'RAML',
        version_coverage: ['raml-1.0', 7],
        export_support: { target_key: 'raml', label: 'RAML' },
        capability: { big: true },
      },
      { label: 'no key' },
      null,
    ]);
    expect(slim).toEqual([
      { key: 'raml', maturity: 'beta', version_coverage: ['raml-1.0'], export_support: { target_key: 'raml' } },
    ]);
    expect(slimFormatMaturityRows({ not: 'an array' })).toEqual([]);
  });

  it('links the notice to the Stable and beta section of Supported formats', () => {
    expect(FORMAT_MATURITY_DOCS_HREF).toMatch(/bring-in\/supported-formats#stable-and-beta$/);
  });
});

describe('format-maturity store', () => {
  const originalFetch = global.fetch;
  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('loads the rows once and shares the result', async () => {
    const fetchMock = jest.fn(async () => ({
      ok: true,
      json: async () => ({ success: true, formats: ROWS }),
    }));
    global.fetch = fetchMock as unknown as typeof fetch;
    await Promise.all([loadFormatMaturity(), loadFormatMaturity()]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/formats/maturity');
    expect(getFormatMaturityIndex().get('raml')).toBe('beta');
  });

  it('leaves the index empty (no badges) when the load fails', async () => {
    global.fetch = jest.fn(async () => {
      throw new Error('offline');
    }) as unknown as typeof fetch;
    await loadFormatMaturity();
    expect(getFormatMaturityIndex().size).toBe(0);
  });

  it('leaves the index empty on a non-OK response', async () => {
    global.fetch = jest.fn(async () => ({ ok: false, json: async () => ({}) })) as unknown as typeof fetch;
    await loadFormatMaturity();
    expect(getFormatMaturityIndex().size).toBe(0);
  });
});

describe('Beta badge', () => {
  beforeEach(() => setFormatMaturityRows(ROWS));

  it('follows a beta format pill (catalog rows, detail header, pickers)', () => {
    render(<FormatPill format="raml" />);
    expect(screen.getByTestId('format-pill')).toHaveTextContent('RAML');
    const badge = screen.getByTestId('format-maturity-badge');
    expect(badge).toHaveTextContent('Beta');
    expect(badge).toHaveClass('fmt-maturity-badge');
    expect(badge).toHaveAttribute('title', expect.stringContaining('not tested in CI'));
  });

  it('is absent on a stable format', () => {
    render(
      <>
        <FormatPill format="openapi-3.1" />
        <FormatPill format="protobuf" />
        <FormatMaturityBadge format="graphql" />
      </>,
    );
    expect(screen.getAllByTestId('format-pill')).toHaveLength(2);
    expect(screen.queryByTestId('format-maturity-badge')).not.toBeInTheDocument();
  });

  it('is absent before the maturities load', () => {
    resetFormatMaturity();
    render(<FormatPill format="raml" />);
    expect(screen.queryByTestId('format-maturity-badge')).not.toBeInTheDocument();
  });

  it('appears when the maturities load after first paint', () => {
    resetFormatMaturity();
    render(<FormatPill format="raml" />);
    act(() => setFormatMaturityRows(ROWS));
    expect(screen.getByTestId('format-maturity-badge')).toBeInTheDocument();
  });

  it('can be turned off on a pill', () => {
    render(<FormatPill format="raml" showMaturity={false} />);
    expect(screen.queryByTestId('format-maturity-badge')).not.toBeInTheDocument();
  });

  it("marks the import wizard's detected format", () => {
    const { rerender } = render(
      <SpecMetaTiles
        metadata={{
          syntaxValid: true,
          syntax: 'yaml',
          format: 'raml',
          version: '1.0',
          formatDisplayName: 'RAML',
          formatSupported: true,
        }}
      />,
    );
    expect(screen.getByTestId('format-maturity-badge')).toBeInTheDocument();
    rerender(
      <SpecMetaTiles
        metadata={{
          syntaxValid: true,
          syntax: 'yaml',
          format: 'openapi',
          version: '3.1.0',
          formatDisplayName: 'OpenAPI',
          formatSupported: true,
        }}
      />,
    );
    expect(screen.queryByTestId('format-maturity-badge')).not.toBeInTheDocument();
  });
});

describe('BetaFormatNotice', () => {
  beforeEach(() => setFormatMaturityRows(ROWS));

  it('shows the one-line notice with the Format maturity link for a beta result', () => {
    render(<BetaFormatNotice formats={['raml']} />);
    const notice = screen.getByTestId('beta-format-notice');
    expect(notice).toHaveTextContent(BETA_RESULT_NOTICE);
    const link = screen.getByRole('link', { name: 'Format maturity' });
    expect(link).toHaveAttribute('href', FORMAT_MATURITY_DOCS_HREF);
    expect(link).toHaveAttribute('target', '_blank');
  });

  it('shows when any of several formats is beta', () => {
    render(<BetaFormatNotice formats={['openapi', null, 'avro']} />);
    expect(screen.getByTestId('beta-format-notice')).toBeInTheDocument();
  });

  it('is absent for a stable or unknown result', () => {
    render(<BetaFormatNotice formats={['openapi', 'mystery', null, undefined]} />);
    expect(screen.queryByTestId('beta-format-notice')).not.toBeInTheDocument();
  });
});

/** Two export targets: OpenAPI (stable) and RAML (beta). */
const TARGETS: ExportTargetsResponse = {
  artifact: 'proj-petstore',
  version: null,
  version_record_id: 'rev-1',
  version_label: '1.0.0',
  targets: (['openapi', 'raml'] as const).map((key) => ({
    descriptor: {
      key,
      format: key === 'openapi' ? 'openapi-3.1' : 'raml-1.0',
      label: key === 'openapi' ? 'OpenAPI' : 'RAML',
      description: `Export as ${key}.`,
      icon: 'file-json',
      paradigm: 'rest',
      multi_file: false,
      needs_toolchain: false,
      available: true,
      unavailable_reason: null,
    },
    capability_profile: {},
    options_schema: {},
    default_options: {},
    fidelity: {
      tier: 'lossless',
      preserved_percent: 100,
      total: 1,
      preserved: 1,
      dropped: 0,
      approximated: 0,
      synthesized: 0,
    },
  })),
} as unknown as ExportTargetsResponse;

describe('ExportTargetGrid maturity (export dialog and Export Studio)', () => {
  beforeEach(() => setFormatMaturityRows(ROWS));

  it('badges the beta target only', () => {
    render(<ExportTargetGrid cards={exportTargetCards(TARGETS)} selectedKey={null} onSelect={() => {}} />);
    expect(
      screen.getByTestId('export-target-raml').querySelector('[data-testid="format-maturity-badge"]'),
    ).not.toBeNull();
    expect(
      screen.getByTestId('export-target-openapi').querySelector('[data-testid="format-maturity-badge"]'),
    ).toBeNull();
  });

  it('hides beta targets under "Stable formats only"', () => {
    render(<ExportTargetGrid cards={exportTargetCards(TARGETS)} selectedKey={null} onSelect={() => {}} />);
    fireEvent.click(screen.getByLabelText('Stable formats only'));
    expect(screen.queryByTestId('export-target-raml')).not.toBeInTheDocument();
    expect(screen.getByTestId('export-target-openapi')).toBeInTheDocument();
  });

  it('never hides the selected target', () => {
    render(<ExportTargetGrid cards={exportTargetCards(TARGETS)} selectedKey="raml" onSelect={() => {}} />);
    fireEvent.click(screen.getByLabelText('Stable formats only'));
    expect(screen.getByTestId('export-target-raml')).toBeInTheDocument();
    // The headline names the beta target with its badge too.
    expect(
      screen.getByTestId('export-fidelity-headline').querySelector('[data-testid="format-maturity-badge"]'),
    ).not.toBeNull();
  });
});

describe('CatalogFormatFacet maturity', () => {
  beforeEach(() => setFormatMaturityRows(ROWS));

  const OPTIONS = [
    { id: 'protobuf', label: 'gRPC / Protobuf', count: 3 },
    { id: 'raml', label: 'RAML', count: 2 },
  ];

  /** Radix `DropdownMenu.Trigger` opens on `pointerdown`, which jsdom does not synthesise. */
  function openMenu() {
    fireEvent.keyDown(screen.getByTestId('catalog-format-facet'), { key: 'Enter' });
  }

  it('badges the beta family and hides it under "Stable formats only"', () => {
    render(<CatalogFormatFacet options={OPTIONS} selected={[]} onChange={() => {}} />);
    openMenu();
    const raml = screen.getByTestId('catalog-format-option-raml');
    expect(raml.querySelector('[data-testid="format-maturity-badge"]')).not.toBeNull();
    expect(
      screen.getByTestId('catalog-format-option-protobuf').querySelector('[data-testid="format-maturity-badge"]'),
    ).toBeNull();

    fireEvent.click(screen.getByTestId('catalog-format-stable-only'));
    expect(screen.queryByTestId('catalog-format-option-raml')).not.toBeInTheDocument();
    expect(screen.getByTestId('catalog-format-option-protobuf')).toBeInTheDocument();
  });

  it('keeps a ticked beta family listed under the filter', () => {
    render(<CatalogFormatFacet options={OPTIONS} selected={['raml']} onChange={() => {}} />);
    openMenu();
    fireEvent.click(screen.getByTestId('catalog-format-stable-only'));
    expect(screen.getByTestId('catalog-format-option-raml')).toBeInTheDocument();
  });
});

describe('maturity styles (light and dark)', () => {
  const css = fs.readFileSync(path.join(__dirname, '../src/app/globals.css'), 'utf8');

  it('colours the badge from theme tokens only, so both themes are covered', () => {
    const block = /\.fmt-maturity-badge \{([^}]*)\}/.exec(css)?.[1] ?? '';
    expect(block).toContain('background: var(--accent-soft)');
    expect(block).toContain('color: var(--accent-fg)');
    expect(block).not.toMatch(/#[0-9a-f]{3,8}\b/i);
  });
});

describe('explicit maturity (design-system gallery specimens)', () => {
  it('draws the badge and notice from an explicit maturity without a loaded index', () => {
    render(
      <>
        <FormatMaturityBadge format="raml" maturity="beta" />
        <BetaFormatNotice formats={['raml']} beta />
      </>,
    );
    expect(screen.getByTestId('format-maturity-badge')).toBeInTheDocument();
    expect(screen.getByTestId('beta-format-notice')).toBeInTheDocument();
  });

  it('lets an explicit stable maturity win over the index', () => {
    setFormatMaturityRows(ROWS);
    render(
      <>
        <FormatMaturityBadge format="raml" maturity="stable" />
        <BetaFormatNotice formats={['raml']} beta={false} />
      </>,
    );
    expect(screen.queryByTestId('format-maturity-badge')).not.toBeInTheDocument();
    expect(screen.queryByTestId('beta-format-notice')).not.toBeInTheDocument();
  });
});
