'use client';

import { AgreementFrame, ConsentTracker } from '@/app/components/ade/agreements';

/**
 * The Consent tab with **Revoke consent** open for one grant (CAG-2.5, #6985).
 *
 * @param props - The agreement's id and the grant to revoke (`null` opens nothing).
 * @returns The page.
 */
export function AgreementRevokeConsentClient({
  id,
  grantId,
}: {
  id: string;
  grantId: string | null;
}) {
  return (
    <AgreementFrame id={id} tab="consent">
      {(api) => <ConsentTracker {...api} revokeGrantId={grantId} />}
    </AgreementFrame>
  );
}
