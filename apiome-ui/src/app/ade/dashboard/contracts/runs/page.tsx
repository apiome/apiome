import { RunsHistoryClient } from '@/app/components/ade/contractsRuns';
import { readRunsQuery } from '@lib/contracts-runs';

/**
 * `/ade/dashboard/contracts/runs` — every contract run of the workspace (SCT-6.5, #7407), with the
 * contract, project, version, verdict, trigger and date filters kept in the address. A thin server
 * wrapper that reads the query.
 *
 * @param props - The query.
 * @returns The page.
 */
export default async function ContractRunsPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  return <RunsHistoryClient query={readRunsQuery(await searchParams)} />;
}
