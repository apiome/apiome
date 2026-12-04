import { AgreementTermsClient } from './AgreementTermsClient';

/**
 * `/ade/dashboard/agreements/[id]/terms` — the SLA Definition Editor (CAG-1.2, #6976): an
 * agreement's clauses, added, edited, removed and reordered without writing JSON. A thin server
 * wrapper that unwraps the id.
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export default async function AgreementTermsPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <AgreementTermsClient id={id} />;
}
