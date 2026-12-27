import {
  getPublicTenants,
  getRecentlyPublishedVersions,
  getMostVersionedProjects,
  getNewestTenants,
} from '../../../../../lib/db/helper';
import { parseProjectRailSort } from '../../../../../lib/cardFacts';
import { HomeClient } from '../../../HomeClient';

/** Nothing is rendered at build time; each page is cached from its first visit (RCB-30, #7609). */
export function generateStaticParams() {
  return [];
}

/**
 * The home page. `/` and `/?projects=operations|grade` (BDX-2.2) are rewritten here
 * (`lib/cached-routes.ts`), so each order of the project rail is one cached page.
 */
export default async function Home({ params }: { params: Promise<{ rail: string }> }) {
  const railSort = parseProjectRailSort((await params).rail);
  const [tenants, recentVersions, popularProjects, newestTenants] = await Promise.all([
    getPublicTenants(),
    getRecentlyPublishedVersions(8),
    getMostVersionedProjects(8, railSort),
    getNewestTenants(8),
  ]);

  return (
    <HomeClient
      tenants={tenants}
      recentVersions={recentVersions}
      popularProjects={popularProjects}
      newestTenants={newestTenants}
      railSort={railSort}
    />
  );
}
