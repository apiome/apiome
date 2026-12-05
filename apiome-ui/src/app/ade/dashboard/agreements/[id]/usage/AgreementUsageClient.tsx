'use client';

import { AgreementFrame, UsageMonitor } from '@/app/components/ade/agreements';

/**
 * The Usage tab inside the agreement's frame (CAG-2.4, #6984).
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export function AgreementUsageClient({ id }: { id: string }) {
  return (
    <AgreementFrame id={id} tab="usage">
      {(api) => <UsageMonitor {...api} />}
    </AgreementFrame>
  );
}
