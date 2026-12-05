'use client';

import { AgreementFrame, DataSharingEditor } from '@/app/components/ade/agreements';

/**
 * The Data sharing tab inside the agreement's frame (CAG-2.1, #6981).
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export function AgreementDataSharingClient({ id }: { id: string }) {
  return (
    <AgreementFrame id={id} tab="data-sharing">
      {(api) => <DataSharingEditor {...api} />}
    </AgreementFrame>
  );
}
