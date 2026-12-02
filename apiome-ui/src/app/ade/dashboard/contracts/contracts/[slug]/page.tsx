import { ContractDetailClient } from '@/app/components/ade/contractsDetail';
import { readDetailQuery } from '@lib/contracts-detail';

/**
 * `/ade/dashboard/contracts/contracts/[slug]` — one saved contract (SCT-6.4, #7406): its policy and
 * latest verdicts, and the **Cases**, **Runs**, **Revisions** and **Settings** tabs. `?tab=` keeps
 * the open tab in the address; a tab that does not exist is reported on the page. A thin server
 * wrapper that unwraps the handle and the query.
 *
 * @param props - The handle and the query.
 * @returns The page.
 */
export default async function ContractDetailPage({
  params,
  searchParams,
}: {
  params: Promise<{ slug: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { slug } = await params;
  return <ContractDetailClient slug={slug} query={readDetailQuery(await searchParams)} />;
}
