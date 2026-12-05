import { AgreementUsageClient } from './AgreementUsageClient';

/**
 * `/ade/dashboard/agreements/[id]/usage` — Data Usage Monitoring (CAG-2.4, #6984): the reads,
 * writes and exports of the shared data against the daily limits of the agreement's data sharing,
 * the compliance indicator, the deviations, the access log and its retention. A thin server wrapper
 * that unwraps the id.
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export default async function AgreementUsagePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <AgreementUsageClient id={id} />;
}
