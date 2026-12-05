'use client';

import { AgreementFrame, ConsentTracker } from '@/app/components/ade/agreements';

/**
 * The Consent tab inside the agreement's frame (CAG-2.2, #6982).
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export function AgreementConsentClient({ id }: { id: string }) {
  return (
    <AgreementFrame id={id} tab="consent">
      {(api) => <ConsentTracker {...api} />}
    </AgreementFrame>
  );
}
