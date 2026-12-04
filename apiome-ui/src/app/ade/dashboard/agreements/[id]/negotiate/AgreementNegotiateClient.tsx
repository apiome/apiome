'use client';

import { AgreementFrame, NegotiationView } from '@/app/components/ade/agreements';

/**
 * The Negotiate tab inside the agreement's frame (CAG-1.4, #6978).
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export function AgreementNegotiateClient({ id }: { id: string }) {
  return (
    <AgreementFrame id={id} tab="negotiate">
      {(api) => <NegotiationView {...api} />}
    </AgreementFrame>
  );
}
