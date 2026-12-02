import { ContractsOverviewClient } from '@/app/components/ade/contractsOverview';
import { readOverviewQuery } from '@lib/contracts-overview';

/**
 * `/ade/dashboard/contracts` — the **Contracts** landing (SCT-6.1, #7403): the area's tab row, what
 * needs attention, and every saved contract. `?q=`, `?filter=` (`failed`, `unchecked`, `never-run`,
 * `passed`) and `?cursor=` are kept in the address; anything there that cannot be used is reported
 * on the page. A thin server wrapper that unwraps the query.
 *
 * @param props - The query.
 * @returns The page.
 */
export default async function ContractsOverviewPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  return <ContractsOverviewClient query={readOverviewQuery(await searchParams)} />;
}
