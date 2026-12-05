'use client';

import { AgreementFrame, RenewalSettings } from '@/app/components/ade/agreements';

/**
 * The Renewal tab inside the agreement's frame (CAG-2.3, #6983).
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export function AgreementRenewalClient({ id }: { id: string }) {
  return (
    <AgreementFrame id={id} tab="renewal">
      {(api) => <RenewalSettings {...api} />}
    </AgreementFrame>
  );
}
