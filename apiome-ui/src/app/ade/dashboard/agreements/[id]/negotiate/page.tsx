import { AgreementNegotiateClient } from './AgreementNegotiateClient';

/**
 * `/ade/dashboard/agreements/[id]/negotiate` — the Contract Negotiation Workflow (CAG-1.4, #6978):
 * the parties of an agreement in review comment on its clauses, propose changes and approve, and
 * the agreement is activated once every required party has approved the same version. A thin server
 * wrapper that unwraps the id.
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export default async function AgreementNegotiatePage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <AgreementNegotiateClient id={id} />;
}
