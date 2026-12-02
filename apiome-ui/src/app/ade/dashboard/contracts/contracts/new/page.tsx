import { ContractsListClient } from '@/app/components/ade/contractsList';
import { readListQuery } from '@lib/contracts-list';

/**
 * `/ade/dashboard/contracts/contracts/new` — the Contracts list with **New contract** open
 * (SCT-6.3, #7405). `?project=` picks the new contract's project (the Check page's save dialog links
 * here with it) and filters the list behind the dialog. A thin server wrapper.
 *
 * @param props - The query.
 * @returns The page.
 */
export default async function NewContractPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = readListQuery(await searchParams, 'new');
  return <ContractsListClient query={query} initialProject={query.project} />;
}
