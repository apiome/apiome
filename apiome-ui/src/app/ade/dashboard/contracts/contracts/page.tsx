import { ContractsListClient } from '@/app/components/ade/contractsList';
import { readListQuery } from '@lib/contracts-list';

/**
 * `/ade/dashboard/contracts/contracts` — **All contracts** (SCT-6.3, #7405): every saved contract
 * with its filters, bulk actions and the Deleted view. `?q=`, `?project=`, `?owner=`, `?label=`,
 * `?filter=` (`failed`, `unchecked`, `never-run`, `passed`), `?view=deleted` and `?cursor=` are kept
 * in the address, and `?import=1` opens **Import contract files**; anything there that cannot be used
 * is reported on the page. A thin server wrapper that unwraps the query.
 *
 * @param props - The query.
 * @returns The page.
 */
export default async function ContractsListPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  return <ContractsListClient query={readListQuery(await searchParams)} />;
}
