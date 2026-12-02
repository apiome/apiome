import { notFound } from 'next/navigation';
import { RunClient } from '@/app/components/ade/contractsRuns';
import { isSequenceNumber } from '@lib/contracts-detail';
import { isContractSlug } from '@lib/contracts-proxy';

/**
 * `/ade/dashboard/contracts/runs/[slug]/[number]` — one run of a saved contract (SCT-6.5, #7407): its
 * verdict, stamps and cases worst first; `?case=` keeps the case shown. Run numbers are per contract,
 * so the address names the contract's handle. A thin server wrapper that checks and unwraps both.
 *
 * @param props - The handle, the run number and the query.
 * @returns The page.
 */
export default async function ContractRunPage({
  params,
  searchParams,
}: {
  params: Promise<{ slug: string; number: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { slug, number } = await params;
  if (!isContractSlug(slug) || !isSequenceNumber(number)) notFound();
  const raw = (await searchParams).case;
  const value = Array.isArray(raw) ? raw[0] : raw;
  const caseIndex = value && /^\d{1,3}$/.test(value) ? Number(value) : null;
  return <RunClient slug={slug} number={Number(number)} caseIndex={caseIndex} />;
}
