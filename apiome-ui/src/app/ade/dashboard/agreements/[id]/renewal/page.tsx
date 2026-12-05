import { AgreementRenewalClient } from './AgreementRenewalClient';

/**
 * `/ade/dashboard/agreements/[id]/renewal` — Expiration & Renewal Management (CAG-2.3, #6983): the
 * agreement's end date and decision deadline, how it renews (manual or automatic, notice lead
 * times), renewing it now, opting out of an automatic renewal and the renewal history. A thin
 * server wrapper that unwraps the id.
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export default async function AgreementRenewalPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <AgreementRenewalClient id={id} />;
}
