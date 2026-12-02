import { WorkflowTraceClient } from '@/app/components/ade/contractsTrace';
import { readTraceQuery } from '@lib/contracts-trace';

/**
 * `/ade/dashboard/contracts/workflows` — **Check a workflow trace** (SCT-6.6, #7408). The project,
 * version, workflow and API version are kept in the address; the trace never is. A thin server wrapper
 * that reads the query.
 *
 * @param props - The query.
 * @returns The page.
 */
export default async function ContractWorkflowsPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  return <WorkflowTraceClient query={readTraceQuery(await searchParams)} />;
}
