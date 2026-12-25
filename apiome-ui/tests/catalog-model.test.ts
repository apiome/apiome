/**
 * The rules the Catalog list runs on (HIVE-7.1, #5318).
 *
 * `catalogModel.ts` is where the screen's decisions moved out of a 1,651-line `page.tsx`, so
 * this suite is where they can be asserted without rendering anything: which chip counts what,
 * which rows the four quick filters keep, what the facet's counts answer, which verbs a row
 * offers, what the header sentence reads and what the permanent-delete gate asks for.
 *
 * Every acceptance criterion of the ticket that is a *rule* rather than a *pixel* is here:
 *
 *   - facet counts reflect the active filter set, and Clear-all restores;
 *   - the identity-group chip's label;
 *   - a deleted item offers exactly two verbs;
 *   - the two views cannot disagree about a score, because there is one derivation.
 */

import {
  CATALOG_FACETS,
  CATALOG_FILTER_ANY,
  CATALOG_GRADE_OPTIONS,
  CATALOG_GRADE_UNSCORED,
  CATALOG_PROTOCOL_OPTIONS,
  CATALOG_SORT_OPTIONS,
  catalogSourceOptions,
  DEFAULT_CATALOG_SORT,
  EMPTY_CATALOG_FILTERS,
  catalogBulkFailureTitle,
  catalogDomainLabel,
  catalogDomainOptions,
  catalogTagOptions,
  catalogCategoryFilterShown,
  catalogConventionOptions,
  CATALOG_CONVENTION_LABELS,
  CATALOG_MAX_TAG_LENGTH,
  CATALOG_UNCATEGORIZED,
  normalizeCatalogTag,
  catalogBulkPlan,
  catalogBulkResultMessage,
  CATALOG_FACT_FORMAT_PILLS,
  catalogFacetCounts,
  catalogFacts,
  catalogFootLabel,
  catalogFormatFacetOptions,
  catalogIdentityGroupLabel,
  catalogItemGradeLetter,
  catalogItemHref,
  catalogLifecycle,
  catalogRowActions,
  catalogScores,
  catalogShortId,
  catalogSortLabel,
  catalogSummaryText,
  catalogVersionsHref,
  catalogVersionsLabel,
  isCatalogItemOpenable,
  isCatalogNarrowed,
  matchesCatalogFacet,
  matchesCatalogFilters,
  permanentDeleteCatalogItemConfirm,
  searchCatalog,
  softDeleteCatalogItemConfirm,
  sortCatalog,
  undeleteCatalogItemConfirm,
  type CatalogItem,
} from '../src/app/components/ade/catalog';

/** A catalog item with everything the model reads, overridable per case. */
function item(partial: Partial<CatalogItem> = {}): CatalogItem {
  return {
    id: '11111111-2222-3333-4444-555555555555',
    tenant_id: 't-acme',
    name: 'Ledger Graph',
    slug: 'ledger-graph',
    description: 'Double-entry ledger schema exposed to finance tooling.',
    enabled: true,
    deleted_at: null,
    created_at: '2026-06-01T00:00:00.000Z',
    updated_at: '2026-08-14T16:02:00.000Z',
    creator_name: 'Ada Lovelace',
    creator_email: 'ada@acme.io',
    metadata: null,
    qualityScore: 91,
    qualityGrade: 'A',
    versionsCount: 3,
    publishable: false,
    sourceFormat: 'graphql',
    protocol: 'graph',
    formatMetadata: { inputKind: 'file', fileName: 'ledger.graphql' },
    ...partial,
  };
}

const LEDGER = item();
const ORDERS = item({
  id: 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
  name: 'Orders RPC',
  slug: 'orders-rpc',
  description: 'Order lifecycle service, as protobuf.',
  sourceFormat: 'protobuf',
  protocol: 'rpc',
  qualityScore: 74,
  qualityGrade: 'C',
  formatMetadata: { inputKind: 'url', sourceUrl: 'https://acme.io/orders.proto' },
});
const EVENTS = item({
  id: 'cccccccc-dddd-eeee-ffff-000000000000',
  name: 'Events Bus',
  slug: 'events-bus',
  description: 'Domain events published to the bus.',
  enabled: false,
  sourceFormat: 'asyncapi',
  protocol: 'event',
  qualityScore: null,
  qualityGrade: null,
  versionsCount: 1,
  formatMetadata: { inputKind: 'paste' },
});
const RETIRED = item({
  id: 'dddddddd-eeee-ffff-0000-111111111111',
  name: 'Legacy Graph',
  slug: 'legacy-graph',
  description: 'Superseded graph, kept for reference.',
  deleted_at: '2026-08-10T00:00:00.000Z',
  sourceFormat: 'graphql',
  protocol: 'graph',
  qualityScore: 58,
  qualityGrade: 'D',
});

const ALL = [LEDGER, ORDERS, EVENTS, RETIRED];

/* -------------------------------------------------------------------------
   Lifecycle
   ------------------------------------------------------------------------- */

describe('lifecycle', () => {
  it('reports one state, not two flags', () => {
    expect(catalogLifecycle(LEDGER)).toBe('active');
    expect(catalogLifecycle(EVENTS)).toBe('disabled');
    expect(catalogLifecycle(RETIRED)).toBe('deleted');
  });

  it('reports a disabled-and-deleted item as deleted — the outer state wins', () => {
    expect(catalogLifecycle(item({ enabled: false, deleted_at: '2026-01-01' }))).toBe('deleted');
  });

  it('opens everything except a deleted item', () => {
    expect(isCatalogItemOpenable(LEDGER)).toBe(true);
    expect(isCatalogItemOpenable(EVENTS)).toBe(true);
    expect(isCatalogItemOpenable(RETIRED)).toBe(false);
  });

  it('routes detail and versions to the two places an item lives', () => {
    expect(catalogItemHref(LEDGER)).toBe(`/ade/dashboard/api-library/${LEDGER.id}`);
    expect(catalogVersionsHref(LEDGER)).toBe(`/ade/dashboard/versions?projectId=${LEDGER.id}`);
  });
});

/* -------------------------------------------------------------------------
   The view chips
   ------------------------------------------------------------------------- */

describe('view chips', () => {
  it('draws the mockup’s four, in order', () => {
    expect([...CATALOG_FACETS]).toEqual(['all', 'active', 'attention', 'deleted']);
  });

  it('counts a deleted item under both "needs attention" and "deleted"', () => {
    // The chips narrow the list; they do not partition it.
    expect(matchesCatalogFacet(RETIRED, 'attention')).toBe(true);
    expect(matchesCatalogFacet(RETIRED, 'deleted')).toBe(true);
    expect(matchesCatalogFacet(RETIRED, 'active')).toBe(false);
  });

  it('counts a disabled item as needing attention without calling it deleted', () => {
    expect(matchesCatalogFacet(EVENTS, 'attention')).toBe(true);
    expect(matchesCatalogFacet(EVENTS, 'deleted')).toBe(false);
  });

  it('counts over whatever it is handed, so the counts follow the other controls', () => {
    expect(catalogFacetCounts(ALL)).toEqual({ all: 4, active: 2, attention: 2, deleted: 1 });
    // Narrow to the two GraphQL rows first: the chips describe *that* set.
    const graphOnly = ALL.filter((row) =>
      matchesCatalogFilters(row, { ...EMPTY_CATALOG_FILTERS, formats: ['graphql'] })
    );
    expect(catalogFacetCounts(graphOnly)).toEqual({ all: 2, active: 1, attention: 1, deleted: 1 });
  });
});

/* -------------------------------------------------------------------------
   Search
   ------------------------------------------------------------------------- */

describe('search', () => {
  it('returns a copy of the list for a blank query', () => {
    const out = searchCatalog(ALL, '   ');
    expect(out).toEqual(ALL);
    expect(out).not.toBe(ALL);
  });

  it('matches the name, the slug and the description', () => {
    expect(searchCatalog(ALL, 'ledger').map((row) => row.name)).toEqual(['Ledger Graph']);
    expect(searchCatalog(ALL, 'orders-rpc').map((row) => row.name)).toEqual(['Orders RPC']);
    expect(searchCatalog(ALL, 'double-entry').map((row) => row.name)).toEqual(['Ledger Graph']);
  });

  it('matches a format by an alias the item does not literally carry', () => {
    // The row is stored as `protobuf`; `grpc` is the word a reader will type.
    expect(ORDERS.sourceFormat).toBe('protobuf');
    expect(searchCatalog(ALL, 'grpc').map((row) => row.name)).toEqual(['Orders RPC']);
  });
});

/* -------------------------------------------------------------------------
   The quick filters
   ------------------------------------------------------------------------- */

describe('quick filters', () => {
  it('starts every axis neutral, which is what Clear-all restores', () => {
    expect(EMPTY_CATALOG_FILTERS).toEqual({
      formats: [],
      protocol: CATALOG_FILTER_ANY,
      source: CATALOG_FILTER_ANY,
      grade: CATALOG_FILTER_ANY,
      domain: CATALOG_FILTER_ANY,
      tag: CATALOG_FILTER_ANY,
      convention: CATALOG_FILTER_ANY,
    });
    for (const row of ALL) expect(matchesCatalogFilters(row, EMPTY_CATALOG_FILTERS)).toBe(true);
  });

  it('offers the neutral option first in all three selects', () => {
    for (const options of [
      CATALOG_PROTOCOL_OPTIONS,
      catalogSourceOptions(),
      CATALOG_GRADE_OPTIONS,
    ]) {
      expect(options[0].value).toBe(CATALOG_FILTER_ANY);
    }
  });

  it('leaves Catalog API source out of the sources while API Sources is held back (RC8)', () => {
    expect(catalogSourceOptions().map((option) => option.value)).not.toContain('connector');
  });

  it('narrows by format family, collapsing gRPC and Protobuf into one', () => {
    const kept = ALL.filter((row) =>
      matchesCatalogFilters(row, { ...EMPTY_CATALOG_FILTERS, formats: ['protobuf'] })
    );
    expect(kept.map((row) => row.name)).toEqual(['Orders RPC']);
  });

  it('narrows by protocol through the registry, so an alias still matches', () => {
    const kept = ALL.filter((row) =>
      matchesCatalogFilters(row, { ...EMPTY_CATALOG_FILTERS, protocol: 'graph' })
    );
    expect(kept.map((row) => row.name)).toEqual(['Ledger Graph', 'Legacy Graph']);
  });

  it('narrows by the input kind the item was imported through', () => {
    const byUrl = ALL.filter((row) =>
      matchesCatalogFilters(row, { ...EMPTY_CATALOG_FILTERS, source: 'url' })
    );
    expect(byUrl.map((row) => row.name)).toEqual(['Orders RPC']);
  });

  it('narrows by the grade the orbs actually show, not by the stored letter alone', () => {
    // No captured grade, but a score — the row still has a letter, and the filter finds it.
    const derived = item({ id: 'e', name: 'Derived', qualityGrade: null, qualityScore: 91 });
    expect(catalogItemGradeLetter(derived)).toBe('A');
    expect(matchesCatalogFilters(derived, { ...EMPTY_CATALOG_FILTERS, grade: 'A' })).toBe(true);
  });

  it('keeps only genuinely unscored rows under Unscored', () => {
    const kept = ALL.filter((row) =>
      matchesCatalogFilters(row, { ...EMPTY_CATALOG_FILTERS, grade: CATALOG_GRADE_UNSCORED })
    );
    expect(kept.map((row) => row.name)).toEqual(['Events Bus']);
  });

  it('composes the four axes', () => {
    const kept = ALL.filter((row) =>
      matchesCatalogFilters(row, {
        formats: ['graphql'],
        protocol: 'graph',
        source: 'file',
        grade: 'A',
      })
    );
    expect(kept.map((row) => row.name)).toEqual(['Ledger Graph']);
  });

  it('knows when anything at all is narrowing the list', () => {
    expect(isCatalogNarrowed('', 'all', EMPTY_CATALOG_FILTERS)).toBe(false);
    expect(isCatalogNarrowed('  ', 'all', EMPTY_CATALOG_FILTERS)).toBe(false);
    expect(isCatalogNarrowed('x', 'all', EMPTY_CATALOG_FILTERS)).toBe(true);
    expect(isCatalogNarrowed('', 'deleted', EMPTY_CATALOG_FILTERS)).toBe(true);
    expect(
      isCatalogNarrowed('', 'all', { ...EMPTY_CATALOG_FILTERS, formats: ['graphql'] })
    ).toBe(true);
    expect(isCatalogNarrowed('', 'all', { ...EMPTY_CATALOG_FILTERS, grade: 'C' })).toBe(true);
  });
});

/* -------------------------------------------------------------------------
   The format facet
   ------------------------------------------------------------------------- */

describe('the format facet', () => {
  it('offers only the families present in the rows it is given', () => {
    expect(catalogFormatFacetOptions(ALL).map((option) => option.id).sort()).toEqual([
      'asyncapi',
      'graphql',
      'protobuf',
    ]);
  });

  it('counts each family over exactly those rows', () => {
    const byId = new Map(catalogFormatFacetOptions(ALL).map((o) => [o.id, o.count]));
    expect(byId.get('graphql')).toBe(2);
    expect(byId.get('protobuf')).toBe(1);
    expect(byId.get('asyncapi')).toBe(1);
  });

  it('counts what ticking would show — the rows the other controls left', () => {
    // The ticket's acceptance criterion. With the Deleted chip on, GraphQL is one row, not two.
    const deletedOnly = ALL.filter((row) => matchesCatalogFacet(row, 'deleted'));
    const byId = new Map(catalogFormatFacetOptions(deletedOnly).map((o) => [o.id, o.count]));
    expect(byId.get('graphql')).toBe(1);
    expect(byId.has('protobuf')).toBe(false);
  });

  it('keeps a ticked family listed at zero, so the menu can always un-tick it', () => {
    const options = catalogFormatFacetOptions([], ['graphql']);
    expect(options).toEqual([{ id: 'graphql', label: 'GraphQL', count: 0 }]);
  });

  it('names the gRPC/Protobuf family once, by its shared label', () => {
    expect(catalogFormatFacetOptions([ORDERS])[0]).toEqual({
      id: 'protobuf',
      label: 'gRPC / Protobuf',
      count: 1,
    });
  });

  it('lists the families alphabetically by label', () => {
    // `localeCompare`, so case does not decide the order: `GraphQL` sorts before
    // `gRPC / Protobuf` on the third letter, not on the second's capitalisation.
    expect(catalogFormatFacetOptions(ALL).map((option) => option.label)).toEqual([
      'AsyncAPI',
      'GraphQL',
      'gRPC / Protobuf',
    ]);
  });
});

/* -------------------------------------------------------------------------
   Scores and copy
   ------------------------------------------------------------------------- */

describe('scores', () => {
  it('prefers the server-captured score — a catalog item is usually server-imported', () => {
    const scores = catalogScores(LEDGER, [
      { overall: 12, grade: 'F', at: '2026-01-01T00:00:00.000Z' } as never,
    ]);
    expect(scores.quality).toBe(91);
    expect(scores.grade).toBe('A');
  });

  it('falls back to this browser’s history when the server has not scored it', () => {
    const scores = catalogScores(item({ qualityScore: null, qualityGrade: null }), [
      { overall: 64, grade: 'C', at: '2026-01-01T00:00:00.000Z' } as never,
    ]);
    expect(scores.quality).toBe(64);
    expect(scores.grade).toBe('C');
  });

  it('reports no score rather than a zero when nothing has measured it', () => {
    const scores = catalogScores(EVENTS);
    expect(scores.quality).toBeNull();
    expect(scores.grade).toBeNull();
  });

  it('carries the revision count both views print', () => {
    expect(catalogScores(LEDGER).versionsCount).toBe(3);
    expect(catalogScores(item({ versionsCount: undefined })).versionsCount).toBe(0);
    expect(catalogVersionsLabel(1)).toBe('1 version');
    expect(catalogVersionsLabel(0)).toBe('0 versions');
  });
});

describe('copy', () => {
  it('prints the mockup’s short id', () => {
    expect(catalogShortId(LEDGER.id)).toBe('cat_111111');
    expect(catalogShortId('4d1e9a2b-0000-0000-0000-000000000000')).toBe('cat_4d1e9a');
  });

  it('prefers the summary, then the description, then says there is neither', () => {
    expect(catalogSummaryText(item({ metadata: { summary: 'Ledger, in GraphQL.' } }))).toBe(
      'Ledger, in GraphQL.'
    );
    expect(catalogSummaryText(item({ metadata: null }))).toBe(
      'Double-entry ledger schema exposed to finance tooling.'
    );
    expect(catalogSummaryText(item({ metadata: null, description: '  ' }))).toBe(
      'No description yet.'
    );
  });

  /** The facts as `id → "value label"` text, the way the line reads them. */
  const factText = (rows: readonly CatalogItem[], showDeleted: boolean) =>
    Object.fromEntries(
      catalogFacts(rows, showDeleted).map((fact) => [
        fact.id,
        fact.labelFirst
          ? `${fact.label} ${fact.value}`
          : [fact.value, fact.label].filter((part) => part !== undefined).join(' '),
      ])
    );

  it('folds every figure of the stat strip into the facts line, over the live catalog only', () => {
    // Three live items, three formats, the mean of 91 and 74, no conversion, one disabled.
    expect(factText(ALL, false)).toEqual({
      items: '3 items',
      formats: '3 formats',
      quality: 'avg API quality B · 83',
      converted: '0 converted to OpenAPI',
      status: '2 active · 1 disabled',
    });
  });

  it('carries one format pill per family, live items only, capped', () => {
    const formats = catalogFacts(ALL, false).find((fact) => fact.id === 'formats')?.formats;
    expect(formats).toEqual(['graphql', 'protobuf', 'asyncapi']);

    const many = ['graphql', 'protobuf', 'asyncapi', 'avro', 'raml', 'wsdl'].map(
      (sourceFormat, index) => item({ id: `id-${index}`, sourceFormat })
    );
    expect(catalogFacts(many, false).find((fact) => fact.id === 'formats')?.formats).toHaveLength(
      CATALOG_FACT_FORMAT_PILLS
    );
  });

  it('names the deleted count only when the switch that reveals them is on', () => {
    expect(factText(ALL, false).status).not.toContain('deleted');
    expect(factText(ALL, true).status).toBe('2 active · 1 disabled · 1 deleted');
  });

  it('counts a conversion and says when nothing is scored', () => {
    const converted = item({
      id: 'z',
      qualityScore: null,
      conversion: { projectId: 'p-1', projectName: 'Ledger API' },
    });
    const text = factText([converted], false);
    expect(text.items).toBe('1 item');
    expect(text.formats).toBe('1 format');
    expect(text.converted).toBe('1 converted to OpenAPI');
    expect(text.quality).toBe('avg API quality —');
  });

  it('draws the status aside in the muted ink', () => {
    expect(catalogFacts(ALL, false).find((fact) => fact.id === 'status')?.muted).toBe(true);
  });

  it('labels the identity-group chip the way the mockup does', () => {
    expect(catalogIdentityGroupLabel('idg_7c21e9aa-bbbb')).toBe('Identity group idg_7c21…');
  });
});

/* -------------------------------------------------------------------------
   Sorting
   ------------------------------------------------------------------------- */

describe('sorting', () => {
  it('starts on name ascending, as the mockup’s toolbar says', () => {
    expect(DEFAULT_CATALOG_SORT).toEqual({ column: 'name', direction: 'asc' });
    expect(catalogSortLabel(null)).toBe('artifact ↑');
  });

  it('offers the mockup’s six menu entries', () => {
    expect(CATALOG_SORT_OPTIONS.map((option) => option.id)).toEqual([
      'name',
      'created',
      'updated',
      'quality',
      'grade',
      'format',
    ]);
  });

  it('orders by the chosen column and direction', () => {
    const byName = sortCatalog(ALL, { column: 'name', direction: 'asc' });
    expect(byName.map((row) => row.name)).toEqual([
      'Events Bus',
      'Ledger Graph',
      'Legacy Graph',
      'Orders RPC',
    ]);
    const desc = sortCatalog(ALL, { column: 'name', direction: 'desc' });
    expect(desc[0].name).toBe('Orders RPC');
  });

  it('falls back to the default for a column no comparator knows', () => {
    expect(sortCatalog(ALL, { column: 'nonsense', direction: 'desc' }).map((r) => r.name)).toEqual(
      sortCatalog(ALL, DEFAULT_CATALOG_SORT).map((r) => r.name)
    );
  });

  it('names a header-only column in the summary, so the phrase is never bare', () => {
    expect(catalogSortLabel({ column: 'protocol', direction: 'desc' })).toBe('protocol ↓');
  });

  it('writes the table foot', () => {
    expect(catalogFootLabel(7, DEFAULT_CATALOG_SORT)).toBe('7 items · sorted by artifact ↑');
    expect(catalogFootLabel(1, DEFAULT_CATALOG_SORT)).toBe('1 item · sorted by artifact ↑');
  });
});

/* -------------------------------------------------------------------------
   Row verbs
   ------------------------------------------------------------------------- */

describe('row verbs', () => {
  it('offers the mockup’s seven on a live item, and never Publish or Edit', () => {
    expect(catalogRowActions(LEDGER)).toEqual({
      details: true,
      versions: true,
      lint: true,
      export: true,
      exportStudio: true, // E1-1: the studio is released (RC7)
      convert: true,
      delete: true,
      undelete: false,
      permanentDelete: false, // deleted items only: the server refuses a live one (#7838)
      categorize: true,
    });
  });

  it('leaves a deleted item exactly two: put it back, or finish the job', () => {
    expect(catalogRowActions(RETIRED)).toEqual({
      details: false,
      versions: false,
      lint: false,
      export: false,
      exportStudio: false,
      convert: false,
      delete: false,
      undelete: true,
      permanentDelete: true,
      categorize: false,
    });
  });

  it('offers Export to another format… only once Export studio is released (E1-1, #6217)', () => {
    const before = process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    try {
      process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'export-studio';
      expect(catalogRowActions(LEDGER)).toMatchObject({ export: true, exportStudio: true });
      expect(catalogRowActions(RETIRED).exportStudio).toBe(false);
    } finally {
      if (before === undefined) delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
      else process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = before;
    }
  });

  it('offers a Viewer only the reads (RC6-H5)', () => {
    const viewer = (permission: string) => permission.endsWith(':view');
    expect(catalogRowActions(LEDGER, viewer)).toMatchObject({
      details: true,
      export: true,
      convert: false,
      delete: false,
      permanentDelete: false,
      categorize: false,
    });
    expect(catalogRowActions(RETIRED, viewer)).toMatchObject({ undelete: false, permanentDelete: false });
  });

  it('gates each write on the permission apiome-rest checks for it', () => {
    const only = (granted: string) => (permission: string) => permission === granted;
    expect(catalogRowActions(LEDGER, only('projects:create')).convert).toBe(true);
    expect(catalogRowActions(LEDGER, only('projects:edit')).categorize).toBe(true);
    expect(catalogRowActions(RETIRED, only('projects:edit')).undelete).toBe(true);
    expect(catalogRowActions(LEDGER, only('projects:delete'))).toMatchObject({ delete: true, permanentDelete: false });
    expect(catalogRowActions(RETIRED, only('projects:delete'))).toMatchObject({ delete: false, permanentDelete: true });
  });

  it('leaves a Viewer only Export… in the bulk bar, however much is selected', () => {
    // Exporting needs only membership (docs/catalog-projects-permission-matrix.json); every write
    // stays closed to a Viewer.
    const viewer = (permission: string) => permission.endsWith(':view');
    expect(catalogBulkPlan([LEDGER, RETIRED], [LEDGER.id, RETIRED.id], viewer)).toEqual({
      deletable: [],
      restorable: [],
      convertible: [],
      exportable: [LEDGER],
    });
  });
});

/* -------------------------------------------------------------------------
   Destructive confirms
   ------------------------------------------------------------------------- */

describe('destructive confirms', () => {
  it('names the item and says how to get it back, without a gate', () => {
    const confirm = softDeleteCatalogItemConfirm(LEDGER);
    expect(confirm.title).toBe('Delete library item "Ledger Graph"?');
    expect(confirm.message).toContain('Show deleted');
    expect(confirm.typeToConfirm).toBeUndefined();
  });

  it('gates a permanent delete on the slug, not on the display name', () => {
    // Two items may share a display name; only one may hold a slug — and the slug is printed
    // on the very card the click came from.
    const confirm = permanentDeleteCatalogItemConfirm(LEDGER);
    expect(confirm.typeToConfirm).toBe('ledger-graph');
    expect(confirm.consequence).toBe('This is permanent and cannot be undone.');
    expect(confirm.confirmLabel).toBe('Delete everything');
  });

  it('falls back to the name rather than opening an ungated confirm', () => {
    const confirm = permanentDeleteCatalogItemConfirm(item({ slug: '   ' }));
    expect(confirm.typeToConfirm).toBe('Ledger Graph');
  });

  it('says what a permanent delete does not touch', () => {
    // A conversion already made is a *project*, and it survives.
    expect(permanentDeleteCatalogItemConfirm(LEDGER).message).toContain('OpenAPI project');
  });

  it('confirms an undelete without dressing it as destruction', () => {
    const confirm = undeleteCatalogItemConfirm(RETIRED);
    expect(confirm.variant).toBe('info');
    expect(confirm.confirmLabel).toBe('Undelete item');
  });
});

/* -------------------------------------------------------------------------
   Selection
   ------------------------------------------------------------------------- */

describe('bulk selection', () => {
  it('splits a mixed selection into the two verbs that apply to it', () => {
    const plan = catalogBulkPlan(ALL, [LEDGER.id, RETIRED.id, EVENTS.id]);
    expect(plan.deletable.map((row) => row.name)).toEqual(['Ledger Graph', 'Events Bus']);
    expect(plan.restorable.map((row) => row.name)).toEqual(['Legacy Graph']);
    // Convert reaches the live rows only — the same gate as the row menu (MFI-28.5).
    expect(plan.convertible.map((row) => row.name)).toEqual(['Ledger Graph', 'Events Bus']);
    // Export… (E1-3) takes the live rows, with the studio released.
    expect(plan.exportable.map((row) => row.name)).toEqual(['Ledger Graph', 'Events Bus']);
  });

  it('ignores an id that is no longer on screen', () => {
    expect(catalogBulkPlan(ALL, ['not-here'])).toEqual({
      deletable: [],
      restorable: [],
      convertible: [],
      exportable: [],
    });
  });

  it('titles the per-item failure report by verb and count', () => {
    const one = [{ id: 'a', name: 'A', reason: 'Forbidden' }];
    const two = [...one, { id: 'b', name: 'B', reason: 'Gone' }];
    expect(catalogBulkFailureTitle('delete', one)).toBe('1 library item could not be deleted');
    expect(catalogBulkFailureTitle('undelete', two)).toBe('2 library items could not be undeleted');
    expect(catalogBulkFailureTitle('convert', two)).toBe('2 library items could not be converted');
  });

  it('states the split when a bulk write is only partly applied', () => {
    expect(catalogBulkResultMessage('Deleted', 5, 5)).toBe('Deleted 5 library items.');
    expect(catalogBulkResultMessage('Deleted', 1, 1)).toBe('Deleted 1 library item.');
    expect(catalogBulkResultMessage('Deleted', 3, 5, 'Forbidden')).toBe(
      'Deleted 3 of 5 library items · 2 refused — Forbidden'
    );
  });
});


/* -------------------------------------------------------------------------
   Categories — domain + tags (MFI-6.3)
   ------------------------------------------------------------------------- */

describe('categories (MFI-6.3)', () => {
  const PAY = item({ id: 'pay', name: 'Payments', domain: 'finance', tags: ['checkout', 'public'] });
  const FEED = item({ id: 'feed', name: 'Feed', domain: 'social', tags: ['public'] });
  const BARE = item({ id: 'bare', name: 'Bare', domain: null, tags: [] });
  const ROWS = [PAY, FEED, BARE];
  const filters = (patch: Partial<typeof EMPTY_CATALOG_FILTERS>) => ({
    ...EMPTY_CATALOG_FILTERS,
    ...patch,
  });
  const kept = (patch: Partial<typeof EMPTY_CATALOG_FILTERS>) =>
    ROWS.filter((row) => matchesCatalogFilters(row, filters(patch))).map((row) => row.id);

  it('filters by domain, and "uncategorized" keeps the items without one', () => {
    expect(kept({ domain: 'finance' })).toEqual(['pay']);
    expect(kept({ domain: CATALOG_UNCATEGORIZED })).toEqual(['bare']);
  });

  it('filters by tag, and "uncategorized" keeps the untagged items', () => {
    expect(kept({ tag: 'public' })).toEqual(['pay', 'feed']);
    expect(kept({ tag: CATALOG_UNCATEGORIZED })).toEqual(['bare']);
  });

  it('combines domain and tag with the other axes', () => {
    expect(kept({ domain: 'social', tag: 'public' })).toEqual(['feed']);
    expect(kept({ domain: 'social', tag: 'checkout' })).toEqual([]);
  });

  it('counts as narrowing, and tolerates a saved state from before the two axes', () => {
    expect(isCatalogNarrowed('', 'all', filters({ tag: 'public' }))).toBe(true);
    const legacy = { formats: [], protocol: 'any', source: 'any', grade: 'any' } as never;
    expect(matchesCatalogFilters(PAY, legacy)).toBe(true);
    expect(isCatalogNarrowed('', 'all', legacy)).toBe(false);
  });

  it('lists only the domains and tags in use, the current choice, then the "none" bucket', () => {
    expect(catalogDomainOptions(ROWS).map((o) => o.value)).toEqual([
      CATALOG_FILTER_ANY,
      // In label order: "Finance" before "Social media entities".
      'finance',
      'social',
      CATALOG_UNCATEGORIZED,
    ]);
    expect(catalogDomainOptions(ROWS, 'iot').map((o) => o.value)).toContain('iot');
    expect(catalogTagOptions(ROWS).map((o) => o.label)).toEqual([
      'All tags',
      'checkout',
      'public',
      'No tags',
    ]);
    expect(catalogTagOptions(ROWS, 'gone').map((o) => o.value)).toContain('gone');
  });

  it('labels domains as the Projects pickers do', () => {
    expect(catalogDomainLabel('finance')).toBe('Finance');
    expect(catalogDomainLabel('iot')).toBe('IoT device schemas');
    expect(catalogDomainLabel('free text')).toBe('free text');
  });

  it('finds an item by its tag in the search box', () => {
    expect(searchCatalog(ROWS, 'checkout').map((row) => row.id)).toEqual(['pay']);
  });

  it('holds a typed tag to the REST rule', () => {
    expect(normalizeCatalogTag('  Payments   Core ')).toEqual({ tag: 'payments core' });
    expect(normalizeCatalogTag('   ')).toEqual({ error: 'A tag cannot be empty.' });
    expect('error' in normalizeCatalogTag('x'.repeat(CATALOG_MAX_TAG_LENGTH + 1))).toBe(true);
    expect('error' in normalizeCatalogTag('Uncategorized')).toBe(true);
    expect('error' in normalizeCatalogTag('bell\u0007')).toBe(true);
  });
});

/* -------------------------------------------------------------------------
   REST hypermedia conventions (MFI-19.6)
   ------------------------------------------------------------------------- */

describe('conventions (MFI-19.6)', () => {
  const ARTICLES = item({ id: 'articles', name: 'Articles', conventions: ['jsonapi'] });
  const ORDERS = item({ id: 'orders', name: 'Orders', conventions: ['hal', 'hal-forms'] });
  const PLAIN = item({ id: 'plain', name: 'Plain', conventions: [] });
  const ROWS = [ARTICLES, ORDERS, PLAIN];
  const kept = (convention: string) =>
    ROWS.filter((row) => matchesCatalogFilters(row, { ...EMPTY_CATALOG_FILTERS, convention })).map(
      (row) => row.id
    );

  it('filters by convention, and "uncategorized" keeps the items declaring none', () => {
    expect(kept('hal')).toEqual(['orders']);
    expect(kept('hal-forms')).toEqual(['orders']);
    expect(kept('jsonapi')).toEqual(['articles']);
    expect(kept(CATALOG_UNCATEGORIZED)).toEqual(['plain']);
    expect(kept(CATALOG_FILTER_ANY)).toEqual(['articles', 'orders', 'plain']);
  });

  it('lists the conventions in use, in the standard order, with their names', () => {
    expect(catalogConventionOptions(ROWS).map((o) => o.label)).toEqual([
      'All conventions',
      'JSON:API',
      'HAL',
      'HAL-FORMS',
      'No convention',
    ]);
    expect(catalogConventionOptions(ROWS, 'hydra').map((o) => o.label)).toContain('Hydra');
    expect(CATALOG_CONVENTION_LABELS['json-ld']).toBe('JSON-LD');
  });

  it('counts as narrowing, and a saved state without it reads as any', () => {
    expect(isCatalogNarrowed('', 'all', { ...EMPTY_CATALOG_FILTERS, convention: 'hal' })).toBe(true);
    const legacy = { ...EMPTY_CATALOG_FILTERS };
    delete legacy.convention;
    expect(isCatalogNarrowed('', 'all', legacy)).toBe(false);
    expect(matchesCatalogFilters(ARTICLES, legacy)).toBe(true);
  });
});

describe('catalogCategoryFilterShown (#6263)', () => {
  const ANY = 'any';
  const bare = [
    { value: ANY, label: 'All domains' },
    { value: 'uncategorized', label: 'No domain' },
  ];
  const used = [bare[0], { value: 'finance', label: 'Finance' }, bare[1]];

  it('hides a category select whose only options are Any and None', () => {
    expect(catalogCategoryFilterShown(bare)).toBe(false);
    expect(catalogCategoryFilterShown(bare, ANY)).toBe(false);
  });

  it('shows it once the catalog uses a value', () => {
    expect(catalogCategoryFilterShown(used)).toBe(true);
  });

  it('keeps a select the reader has set, so it can be cleared', () => {
    expect(catalogCategoryFilterShown(bare, 'uncategorized')).toBe(true);
  });
});
