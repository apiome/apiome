'use client';

import { useCallback, useMemo, useState } from 'react';
import type { BrowseFacetAxis, BrowseFacetSelection } from '../../../../lib/browseFacets';
import {
  NO_FACET_SELECTION,
  computeFacetOptions,
  describeFacetSelection,
  filterByFacets,
  formatLabel,
  hasFacetSelection,
  paradigmLabel,
  toggleFacet,
} from '../../../../lib/browseFacets';
import { AppShell } from '../../components/AppShell';
import { Breadcrumb } from '../../components/Breadcrumb';
import { DataTable } from '../../components/DataTable';
import { EntityHeader } from '../../components/EntityHeader';
import { FacetFilter, FacetValueChips } from '../../components/FacetFilter';
import { IntentLink } from '../../components/IntentLink';
import { SpecCard } from '../../components/SpecCard';
import { useStoredPref } from '../../components/search/useStoredPref';
import { formatCount, formatDate } from '../../../../lib/format';
import { sanitizeSearchInput, SAFE_SEARCH_HTML_PATTERN } from '../../utils/searchValidation';
import { siteManifestLinks, xregistryRegistryUrl } from '../../../../lib/agentic/siteManifest';
import {
  PROJECT_SORT_OPTIONS,
  parseProjectSort,
  pickCardFacts,
  sortProjectsByFacts,
  type CardFacts,
  type ProjectSort,
} from '../../../../lib/cardFacts';
import { productHref, type PortalProductSummary } from '../../../../lib/products/portalProducts';
import { basePath as configuredBasePath } from '../../../../lib/basePath';

interface Tenant {
  id: string;
  name: string;
  slug: string;
  description?: string | null;
  created_at?: string | Date;
}

/** A project row: identity, facet roll-up, and its latest version's card facts (BDX-2.2). */
interface Project extends Partial<CardFacts> {
  id: string;
  name: string;
  slug: string;
  description?: string;
  created_at?: string;
  /**
   * Distinct paradigms across the project's published public versions, under the stored column's
   * name (MFI-6.1).
   */
  protocols?: string[] | null;
  /** Distinct source formats across the project's published public versions (MFI-6.1). */
  formats?: string[] | null;
}

interface TenantClientProps {
  tenant: Tenant;
  projects: Project[];
  /** The tenant's API products on the portal (APX-1.3, #6100); the section hides when empty. */
  products?: PortalProductSummary[];
  tenantSlug: string;
  /** The REST root browsers reach, from the server (`publicConfig()`). */
  restApiBaseUrl: string;
}

type LayoutMode = 'grid' | 'table';
const LAYOUT_KEY = 'apiome-browse:tenant-layout';

/**
 * Read the stored layout (a bare `grid` / `table` string); anything else falls back to the grid.
 *
 * @param raw - The stored string.
 * @returns The layout to show.
 */
function parseLayout(raw: string): LayoutMode {
  return raw === 'table' ? 'table' : 'grid';
}

/** Store the layout as the bare string, as earlier versions did, so a saved choice survives. */
function serializeLayout(mode: LayoutMode): string {
  return mode;
}

function monogram(name: string): string {
  const parts = name.trim().split(/\s+/).slice(0, 2);
  return parts.map((p) => p[0]?.toUpperCase() ?? '').join('') || name[0]?.toUpperCase() || '?';
}

/**
 * The paradigm/format chips a project card shows, so a visitor can see what a project *is* without
 * opening it — and recognise why it matched the active facet (MFI-6.1).
 */
function projectFacetMeta(project: Project): { label: string; value?: string }[] {
  const meta: { label: string; value?: string }[] = [];
  const protocols = project.protocols ?? [];
  const formats = project.formats ?? [];
  if (protocols.length > 0) {
    meta.push({ label: 'Paradigm', value: protocols.map(paradigmLabel).join(', ') });
  }
  if (formats.length > 0) {
    meta.push({ label: 'Format', value: formats.map(formatLabel).join(', ') });
  }
  return meta;
}

export function TenantClient({ tenant, projects, products = [], tenantSlug, restApiBaseUrl }: TenantClientProps) {
  const basePath = configuredBasePath();
  // The stored layout arrives after hydration (useStoredPref returns the grid as the server
  // snapshot), so the server HTML and the first client render agree (#7593).
  const [layout, updateLayout] = useStoredPref<LayoutMode>(LAYOUT_KEY, 'grid', parseLayout, serializeLayout);
  const [query, setQuery] = useState('');
  const [facets, setFacets] = useState<BrowseFacetSelection>(NO_FACET_SELECTION);
  const [sort, setSort] = useState<ProjectSort>('name');

  const onToggleFacet = useCallback((axis: BrowseFacetAxis, value: string) => {
    setFacets((current) => toggleFacet(current, axis, value));
  }, []);

  const onClearFacets = useCallback(() => setFacets(NO_FACET_SELECTION), []);

  // Text search first: the facet chips count what the current search left on screen, and the
  // counts ignore the facet selection itself so the row always shows what else can be picked.
  const searchedProjects = useMemo(() => {
    if (!query.trim()) return projects;
    const q = query.toLowerCase();
    return projects.filter(
      (p) =>
        p.name.toLowerCase().includes(q) ||
        p.slug.toLowerCase().includes(q) ||
        (p.description ?? '').toLowerCase().includes(q)
    );
  }, [projects, query]);

  const paradigmOptions = useMemo(
    () => computeFacetOptions(searchedProjects, 'paradigm'),
    [searchedProjects]
  );
  const formatOptions = useMemo(
    () => computeFacetOptions(searchedProjects, 'format'),
    [searchedProjects]
  );

  const filteredProjects = useMemo(
    () => sortProjectsByFacts(filterByFacets(searchedProjects, facets), sort),
    [searchedProjects, facets, sort]
  );

  // The table view keeps its own search box, so it only takes the facet narrowing (and the sort,
  // until a column header is clicked).
  const facetedProjects = useMemo(
    () => sortProjectsByFacts(filterByFacets(projects, facets), sort),
    [projects, facets, sort]
  );

  const facetsActive = hasFacetSelection(facets);
  const emptyFilterSummary = [query.trim() ? `"${query.trim()}"` : '', describeFacetSelection(facets)]
    .filter(Boolean)
    .join(' · ');

  return (
    <AppShell containerSize="wide">
      <div className="space-y-8 py-8">
        <Breadcrumb items={[{ label: tenant.name }]} />

        <EntityHeader
          variant="tenant"
          title={tenant.name}
          subtitle={`/${tenant.slug}`}
          description={tenant.description ?? undefined}
          monogram={monogram(tenant.name)}
          meta={[
            { label: 'Projects', value: projects.length },
            {
              label: 'Joined',
              value: formatDate(tenant.created_at) ?? '—',
            },
            { label: 'Visibility', value: 'Public' },
          ]}
        />

        {/* Agentic-web manifests (MFX-32.3, #4297; links from lib, MFX-32.5): plain anchors to route handlers. */}
        <div className="flex flex-wrap items-center gap-2 text-[13px] text-zinc-500 dark:text-zinc-400">
          <span>For agents:</span>
          {siteManifestLinks(tenantSlug, basePath).map((link) => (
            <a
              key={link.kind}
              href={link.href}
              className="inline-flex items-center rounded-md border border-zinc-200 bg-white px-2.5 py-1 font-mono text-xs font-medium text-zinc-700 shadow-xs transition-colors hover:bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
              title={link.title}
            >
              {link.kind}
            </a>
          ))}
          {/* The read-only xRegistry over the same public artifacts (MFX-34.2): for CloudEvents tooling. */}
          <a
            href={xregistryRegistryUrl(tenantSlug, restApiBaseUrl)}
            className="inline-flex items-center rounded-md border border-zinc-200 bg-white px-2.5 py-1 font-mono text-xs font-medium text-zinc-700 shadow-xs transition-colors hover:bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
            title="Read-only xRegistry of every published schema and CloudEvents message definition"
          >
            xRegistry
          </a>
        </div>

        {products.length > 0 && <ProductsSection products={products} tenantSlug={tenantSlug} />}

        <section className="space-y-4">
          <header className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-50">
                Projects
              </h2>
              <p className="mt-0.5 text-[13px] text-zinc-500 dark:text-zinc-400">
                {facetsActive
                  ? `${facetedProjects.length} of ${projects.length} project${
                      projects.length === 1 ? '' : 's'
                    } match the selected paradigm/format.`
                  : `${projects.length} project${
                      projects.length === 1 ? '' : 's'
                    } with at least one published version.`}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {projects.length > 1 && (
                <label className="flex items-center gap-1.5 text-[12px] text-zinc-500 dark:text-zinc-400">
                  Sort
                  <select
                    value={sort}
                    onChange={(e) => setSort(parseProjectSort(e.target.value))}
                    className="h-9 rounded-md border border-zinc-200 bg-white px-2 text-sm text-zinc-900 shadow-xs focus-visible:border-[var(--brand)] focus-visible:outline-none dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100"
                    data-testid="project-sort"
                  >
                    {PROJECT_SORT_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {projects.length > 0 && (
                <div className="relative max-w-xs">
                  <svg
                    className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth={1.75}
                    viewBox="0 0 24 24"
                  >
                    <path strokeLinecap="round" strokeLinejoin="round" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                  </svg>
                  <input
                    type="text"
                    value={query}
                    onChange={(e) => setQuery(sanitizeSearchInput(e.target.value))}
                    pattern={SAFE_SEARCH_HTML_PATTERN}
                    placeholder="Filter projects..."
                    className="h-9 w-64 rounded-md border border-zinc-200 bg-white pl-9 pr-3 text-sm text-zinc-900 placeholder-zinc-400 shadow-xs transition-colors focus-visible:border-[var(--brand)] focus-visible:outline-none dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100 dark:placeholder-zinc-500"
                  />
                </div>
              )}
              <div
                role="tablist"
                aria-label="Layout"
                className="flex items-center gap-1 rounded-md border border-zinc-200 bg-white p-0.5 shadow-xs dark:border-zinc-800 dark:bg-zinc-900"
              >
                <LayoutToggle
                  active={layout === 'grid'}
                  onClick={() => updateLayout('grid')}
                  label="Grid view"
                >
                  <svg className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.75} viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M4 6a2 2 0 012-2h4v6H4V6zm10-2h4a2 2 0 012 2v4h-6V4zm-4 10v6H6a2 2 0 01-2-2v-4h6zm4 0h6v4a2 2 0 01-2 2h-4v-6z" />
                  </svg>
                </LayoutToggle>
                <LayoutToggle
                  active={layout === 'table'}
                  onClick={() => updateLayout('table')}
                  label="Table view"
                >
                  <svg className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.75} viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h16" />
                  </svg>
                </LayoutToggle>
              </div>
            </div>
          </header>

          {projects.length > 0 && (
            <FacetFilter
              paradigmOptions={paradigmOptions}
              formatOptions={formatOptions}
              selection={facets}
              onToggle={onToggleFacet}
              onClear={onClearFacets}
              entityLabel="projects"
            />
          )}

          {projects.length === 0 ? (
            <div className="rounded-xl border border-dashed border-zinc-300 bg-white/40 p-10 text-center dark:border-zinc-700 dark:bg-zinc-900/40">
              <p className="text-sm text-zinc-500 dark:text-zinc-400">
                No projects with published versions available.
              </p>
            </div>
          ) : layout === 'grid' ? (
            filteredProjects.length === 0 ? (
              <div className="rounded-xl border border-dashed border-zinc-300 bg-white/40 p-6 text-center text-sm text-zinc-500 dark:border-zinc-700 dark:bg-zinc-900/40 dark:text-zinc-500">
                No projects match {emptyFilterSummary || 'the current filters'}.
              </div>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                {filteredProjects.map((p) => (
                  <SpecCard
                    key={p.id}
                    variant="project"
                    href={`/tenant/${tenantSlug}/${p.slug}`}
                    title={p.name}
                    subtitle={`/${p.slug}`}
                    description={p.description}
                    facts={pickCardFacts(p)}
                    factsOmit={['format']}
                    meta={[
                      ...projectFacetMeta(p),
                      ...(p.created_at
                        ? [
                            {
                              label: 'Created',
                              value: formatDate(p.created_at),
                            },
                          ]
                        : []),
                    ]}
                  />
                ))}
              </div>
            )
          ) : (
            <DataTable
              data={facetedProjects}
              keyField="id"
              getRowHref={(project) => `/tenant/${tenantSlug}/${project.slug}`}
              searchable={true}
              searchPlaceholder="Search projects..."
              searchFields={['name', 'slug', 'description']}
              emptyMessage={
                facetsActive
                  ? 'No projects match the selected paradigm/format.'
                  : 'No projects with published versions available.'
              }
              columns={[
                {
                  key: 'name',
                  header: 'Project',
                  sortable: true,
                  render: (project) => (
                    <div className="flex items-center gap-3">
                      <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-gradient-to-br from-blue-500/15 to-blue-500/5 text-blue-700 ring-1 ring-inset ring-blue-500/30 dark:text-blue-300">
                        <svg className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.75} viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                        </svg>
                      </div>
                      <div className="min-w-0">
                        <div className="truncate font-medium text-zinc-900 group-hover:text-[var(--brand)] dark:text-zinc-50">
                          {project.name}
                        </div>
                        <div className="truncate text-xs text-zinc-500 dark:text-zinc-400">
                          /{project.slug}
                        </div>
                      </div>
                    </div>
                  ),
                },
                {
                  key: 'description',
                  header: 'Description',
                  render: (project) => (
                    <span className="line-clamp-2 text-zinc-600 dark:text-zinc-400">
                      {project.description || '—'}
                    </span>
                  ),
                },
                {
                  key: 'protocols',
                  header: 'Paradigm / Format',
                  width: 'w-48',
                  render: (project) => (
                    <FacetValueChips protocols={project.protocols} formats={project.formats} />
                  ),
                },
                {
                  key: 'operation_count',
                  header: 'Operations',
                  width: 'w-28',
                  sortable: true,
                  render: (project) => (
                    <span className="tabular-nums text-zinc-700 dark:text-zinc-300">
                      {project.operation_count ? formatCount(project.operation_count) : '—'}
                    </span>
                  ),
                },
                {
                  key: 'quality_grade',
                  header: 'Grade',
                  width: 'w-20',
                  sortable: true,
                  render: (project) => (
                    <span className="font-medium text-zinc-700 dark:text-zinc-300" title={
                      project.quality_score != null ? `Score ${project.quality_score} of 100` : undefined
                    }>
                      {project.quality_grade || '—'}
                    </span>
                  ),
                },
                {
                  key: 'created_at',
                  header: 'Created',
                  width: 'w-32',
                  sortable: true,
                  render: (project) => (
                    <span className="text-zinc-500 dark:text-zinc-400">
                      {formatDate(project.created_at) ?? '—'}
                    </span>
                  ),
                },
                {
                  key: 'actions',
                  header: '',
                  width: 'w-12',
                  render: () => (
                    <svg
                      className="h-4 w-4 text-zinc-400 transition-colors group-hover:text-[var(--brand)]"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth={2}
                      viewBox="0 0 24 24"
                    >
                      <path strokeLinecap="round" strokeLinejoin="round" d="M9 5l7 7-7 7" />
                    </svg>
                  ),
                },
              ]}
            />
          )}
        </section>
      </div>
    </AppShell>
  );
}

/**
 * The tenant's API products (APX-1.3, #6100): one card per `portal` product, linking to its page.
 */
function ProductsSection({ products, tenantSlug }: { products: PortalProductSummary[]; tenantSlug: string }) {
  return (
    <section id="products" className="space-y-3" aria-labelledby="tenant-products-heading" data-testid="tenant-products">
      <div>
        <h2 id="tenant-products-heading" className="product-section-title">
          Products
        </h2>
        <p className="product-section-hint">
          Bundles of APIs you can request access to, each with its plans.
        </p>
      </div>
      <ul className="product-cards">
        {products.map((product) => (
          <li key={product.slug}>
            <IntentLink href={productHref(tenantSlug, product.slug)} className="product-card" data-testid="tenant-product-card">
              <span className="flex items-center justify-between gap-2">
                <span className="product-card-name">{product.name}</span>
                {product.state === 'deprecated' && (
                  <span className="product-badge product-badge-warning">Deprecated</span>
                )}
              </span>
              <span className="product-card-summary">{product.summary || 'An API product.'}</span>
              <span className="product-card-facts">
                {product.memberCount} {product.memberCount === 1 ? 'member' : 'members'} · {product.planCount}{' '}
                {product.planCount === 1 ? 'plan' : 'plans'}
              </span>
            </IntentLink>
          </li>
        ))}
      </ul>
    </section>
  );
}

function LayoutToggle({
  active,
  onClick,
  label,
  children,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      aria-label={label}
      onClick={onClick}
      className={`flex h-7 w-7 items-center justify-center rounded transition-colors ${
        active
          ? 'bg-zinc-100 text-zinc-900 dark:bg-zinc-800 dark:text-zinc-50'
          : 'text-zinc-500 hover:bg-zinc-50 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800/60 dark:hover:text-zinc-50'
      }`}
    >
      {children}
    </button>
  );
}
