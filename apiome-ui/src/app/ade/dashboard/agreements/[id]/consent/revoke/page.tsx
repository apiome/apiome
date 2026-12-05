import { AgreementRevokeConsentClient } from './AgreementRevokeConsentClient';

/**
 * `/ade/dashboard/agreements/[id]/consent/revoke?grant=<grant id>` — Consent Revocation & Data
 * Recall (CAG-2.5, #6985): the Consent tab with the **Revoke consent** confirm open for one grant
 * (a reason, the deletion deadline and the data recall it sends). Without a `grant` it is the
 * Consent tab. A thin server wrapper that unwraps the id and the grant.
 *
 * @param props - The agreement's id and the search params.
 * @returns The page.
 */
export default async function AgreementRevokeConsentPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ grant?: string | string[] }>;
}) {
  const { id } = await params;
  const { grant } = await searchParams;
  return (
    <AgreementRevokeConsentClient id={id} grantId={typeof grant === 'string' ? grant : null} />
  );
}
