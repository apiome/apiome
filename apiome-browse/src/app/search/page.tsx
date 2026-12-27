import type { Metadata } from 'next';
import { headers } from 'next/headers';
import { searchPublicMcpCatalog } from '../../../lib/db/helper';
import { runCatalogSearch, runHitVersionsLookup } from '../../../lib/db/search';
import { searchPageLimiter } from '../../../lib/http/visitorLimit';
import { resolveSearchRequest, type SearchUrlState } from '../../../lib/search/params';
import { textNeedles } from '../../../lib/search/query';
import { sanitizeSearchInput } from '../utils/searchValidation';
import { SearchClient } from './SearchClient';
import { TooManySearches } from './TooManySearches';

export const dynamic = 'force-dynamic';

type RawParams = Record<string, string | string[] | undefined>;

function first(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

/** The MCP engine takes plain words; operators belong to the catalog engine. */
function mcpQueryFor(request: ReturnType<typeof resolveSearchRequest>): string {
  return textNeedles(request.parsed).join(' ');
}

export async function generateMetadata({ searchParams }: { searchParams: Promise<RawParams> }): Promise<Metadata> {
  const q = sanitizeSearchInput(first((await searchParams).q) ?? '').trim();
  return {
    title: q ? `${q} — Search · Apiome Browse` : 'Search · Apiome Browse',
    description: 'Search operations, schemas, projects and organizations across every published public API specification.',
  };
}

export default async function SearchPage({ searchParams }: { searchParams: Promise<RawParams> }) {
  // REL-9 (#8097): `src/proxy.ts` answers 429 once the budget is spent. This counts the search, and stops the
  // ones that passed the proxy at the same moment.
  if (!searchPageLimiter().take(await headers()).allowed) return <TooManySearches />;

  const sp = await searchParams;
  const state: SearchUrlState = {
    q: sanitizeSearchInput(first(sp.q) ?? ''),
    scope: first(sp.scope),
    type: sp.type,
    org: sp.org,
    method: sp.method,
    format: sp.format,
    paradigm: sp.paradigm,
    severity: sp.severity,
    after: first(sp.after),
    before: first(sp.before),
    sort: first(sp.sort),
    page: first(sp.page),
    all: first(sp.all),
  };
  const request = resolveSearchRequest(state);
  const mcpQuery = mcpQueryFor(request);

  // DBP-1.27: the MCP catalog is searched only on its own tab (where the catalog statement does
  // not run at all). The other tabs show the MCP tab without a count.
  const onMcpTab = request.scope === 'mcp';
  const [response, mcpHits] = await Promise.all([
    runCatalogSearch(request),
    onMcpTab ? (mcpQuery ? searchPublicMcpCatalog(mcpQuery, 'relevance') : Promise.resolve([])) : Promise.resolve(null),
  ]);

  // BDX-2.6: one follow-up query fills the version quick-switch menus of the page's hits — the
  // newest versions of each hit's project; a menu loads the rest when asked.
  const hitVersions = await runHitVersionsLookup(response.rows);

  return (
    <SearchClient
      request={request}
      response={response}
      hitVersions={hitVersions.versions}
      hitVersionCounts={hitVersions.counts}
      mcpHits={mcpHits}
      mcpQuery={mcpQuery}
    />
  );
}
