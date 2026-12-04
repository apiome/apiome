'use client';

import { AgreementFrame, TermsEditor } from '@/app/components/ade/agreements';

/**
 * The Terms tab inside the agreement's frame (CAG-1.2, #6976).
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export function AgreementTermsClient({ id }: { id: string }) {
  return (
    <AgreementFrame id={id} tab="terms">
      {(api) => <TermsEditor {...api} />}
    </AgreementFrame>
  );
}
