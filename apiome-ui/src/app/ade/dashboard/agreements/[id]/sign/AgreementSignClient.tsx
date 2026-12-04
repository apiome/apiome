'use client';

import { AgreementFrame, SigningView } from '@/app/components/ade/agreements';
import { useAuthSession } from '@lib/auth/session-client';

/**
 * The Sign tab inside the agreement's frame (CAG-1.5, #6979). The signed-in member's profile name
 * is the signature block's starting name.
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export function AgreementSignClient({ id }: { id: string }) {
  const { data } = useAuthSession();
  return (
    <AgreementFrame id={id} tab="sign">
      {(api) => <SigningView {...api} signerName={data?.user?.name ?? ''} />}
    </AgreementFrame>
  );
}
