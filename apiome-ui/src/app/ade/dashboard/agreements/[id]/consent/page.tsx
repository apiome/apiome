import { AgreementConsentClient } from './AgreementConsentClient';

/**
 * `/ade/dashboard/agreements/[id]/consent` — Consent Tracking Engine (CAG-2.2, #6982): the consent
 * granted for each class the agreement shares, the append-only consent log, recording and revoking
 * consent and exporting the audit trail. A thin server wrapper that unwraps the id.
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export default async function AgreementConsentPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <AgreementConsentClient id={id} />;
}
