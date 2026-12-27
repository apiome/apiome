import { getPublicMcpEndpointsByHost } from '../../../../../lib/db/helper';
import { McpBrowseClient } from '../../../mcp/McpBrowseClient';

export const metadata = {
  title: 'MCP Library — Apiome',
  description:
    'Browse published public Model Context Protocol servers by site, ranked by quality grade.',
};

/** Nothing is rendered at build time; each page is cached from its first visit (RCB-30, #7609). */
export function generateStaticParams() {
  return [];
}

/**
 * The MCP index. `/mcp` and `/mcp?page=2` are rewritten here (`lib/cached-routes.ts`), so each page of
 * 100 servers (DBP-1.27) is one cached page.
 */
export default async function McpBrowsePage({ params }: { params: Promise<{ page: string }> }) {
  const page = Number.parseInt((await params).page, 10);
  const index = await getPublicMcpEndpointsByHost(Number.isFinite(page) ? page : 1);
  return <McpBrowseClient index={index} />;
}
